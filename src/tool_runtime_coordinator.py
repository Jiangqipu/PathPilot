from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Set, TYPE_CHECKING
import re

from src.multi_mcp_manager import MultiMCPManager
from src.rules_registry import get_rules_registry

if TYPE_CHECKING:
    from src.unified_llm_manager import UnifiedLLMManager
    from src.telemetry import TelemetryRecorder


@dataclass(frozen=True)
class RepetitionPolicy:
    window: int
    threshold: int
    patterns: Tuple[str, ...]


class ToolRuntimeCoordinator:
    """Centralise tool-specific runtime policies for LangGraphApp.

    The coordinator loads a JSON policy file and exposes helpers for:
    - disabling tools at runtime
    - applying fallback strategies after tool execution
    - writing structured results into the shared session context
    - running optional parallel verification calls
    - providing repetition policy metadata for stagnation detection
    """

    DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "tool_runtime_policy.json"

    def __init__(
        self,
        mcp_manager: MultiMCPManager,
        config_path: Optional[Path] = None,
        llm_manager: Optional["UnifiedLLMManager"] = None,
        telemetry_recorder: Optional["TelemetryRecorder"] = None,
    ) -> None:
        self.mcp_manager = mcp_manager
        self._llm_manager = llm_manager
        self._config = self._load_config(config_path)
        self._tool_profiles: Dict[str, Dict[str, Any]] = self._config.get("tools", {})
        self._disabled_tools = set(self._config.get("general", {}).get("disabled_tools", []))
        repetition_cfg = self._config.get("general", {})
        self._repetition_policy = RepetitionPolicy(
            window=int(repetition_cfg.get("repetition_window", 4) or 4),
            threshold=int(repetition_cfg.get("repetition_threshold", 5) or 5),
            patterns=tuple(repetition_cfg.get("repetition_patterns", []) or []),
        )
        self._cooldown_seconds = int(repetition_cfg.get("cooldown_seconds", 0) or 0)
        self._cooldown_cache: Dict[str, float] = {}
        self._completed_signatures: Set[str] = set()
        self._name_cache_key = "_name_cache"
        self._city_cache_key = "_city_cache"
        self._city_alias_cache: Dict[str, str] = {}
        self._telemetry = telemetry_recorder
        resilience_cfg = (self._config.get("general", {}) or {}).get("resilience", {}) or {}
        self._resilience_enabled = bool(resilience_cfg.get("enabled", False)) and self._telemetry is not None
        self._resilience_window = int(resilience_cfg.get("window", 10) or 10)
        self._resilience_threshold = float(resilience_cfg.get("threshold", 0.6) or 0.6)
        self._resilience_min_failures = int(resilience_cfg.get("min_failures", 3) or 3)
        self._resilience_cooldown = int(resilience_cfg.get("cooldown", 180) or 180)
        self._resilience_exempt = set(resilience_cfg.get("exempt_tools", []) or [])
        self._resilience_state: Dict[str, float] = {}

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------
    def _make_signature(self, tool_full_name: str, tool_args: Dict[str, Any]) -> str:
        try:
            payload = json.dumps(tool_args or {}, sort_keys=True, ensure_ascii=False)
        except TypeError:
            payload = str(tool_args)
        return f'{tool_full_name}|{payload}'

    def should_skip_tool(self, tool_full_name: str, tool_args: Dict[str, Any]) -> bool:
        if self._cooldown_seconds <= 0:
            return False
        signature = self._make_signature(tool_full_name, tool_args)
        expiry = self._cooldown_cache.get(signature)
        if expiry is None:
            return False
        if time.time() - expiry >= self._cooldown_seconds:
            self._cooldown_cache.pop(signature, None)
            return False
        return True

    @property
    def disabled_tools(self) -> Iterable[str]:
        return self._disabled_tools

    def is_disabled(self, tool_full_name: str) -> bool:
        return tool_full_name in self._disabled_tools

    @property
    def repetition_policy(self) -> RepetitionPolicy:
        return self._repetition_policy

    @property
    def telemetry(self) -> Optional["TelemetryRecorder"]:
        return self._telemetry

    @property
    def completed_signatures(self) -> set[str]:
        """Expose a copy of tool signatures that already produced usable results."""
        return set(self._completed_signatures)

    def consume_completed_signatures(self) -> set[str]:
        """Return and clear signatures captured after successful tool invocations."""
        completed = set(self._completed_signatures)
        self._completed_signatures.clear()
        return completed

    def normalize_city_value(
        self,
        value: Any,
        session_ctx: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        cleaned = self._clean_city_string(value)
        if cleaned is None:
            return None

        key = cleaned.lower()
        session_aliases = None
        if isinstance(session_ctx, dict):
            session_aliases = session_ctx.setdefault("city_aliases", {})
            canonical = session_aliases.get(key)
            if canonical:
                self._city_alias_cache[key] = canonical
                return canonical

        canonical = self._city_alias_cache.get(key)
        if canonical:
            if session_aliases is not None:
                session_aliases[key] = canonical
            return canonical

        canonical = self._normalize_city_tokens(cleaned)
        if not canonical:
            return None
        self._register_city_alias(
            key,
            canonical,
            session_aliases,
            source_alias=cleaned,
        )
        return canonical

    def tool_failure_stats(self, tool_name: str, window: int = 10) -> Dict[str, Any]:
        if not self._telemetry:
            return {"total": 0, "failures": 0, "failure_ratio": 0.0, "error_breakdown": {}}
        try:
            return self._telemetry.failure_stats(tool_name, window=window)
        except Exception:
            return {"total": 0, "failures": 0, "failure_ratio": 0.0, "error_breakdown": {}}

    def _register_city_alias(
        self,
        alias_key: str,
        canonical: str,
        session_aliases: Optional[Dict[str, str]] = None,
        *,
        source_alias: Optional[str] = None,
    ) -> None:
        if not alias_key or not canonical:
            return
        alias_norm = alias_key.strip().lower()
        canonical_norm = canonical.strip()
        if not alias_norm or not canonical_norm:
            return
        canonical_lower = canonical_norm.lower()

        variants: set[str] = set()

        def _capture(key: Optional[str]) -> None:
            if not key:
                return
            variants.add(key)
            if key.endswith("市") and len(key) > 1:
                variants.add(key[:-1])

        _capture(alias_norm)
        _capture(canonical_lower)
        if not canonical_lower.isascii() and not canonical_lower.endswith("市") and canonical_lower:
            variants.add(f"{canonical_lower}市")

        root_alias = source_alias.strip() if isinstance(source_alias, str) else alias_norm

        for variant in variants:
            if not variant:
                continue
            previous = self._city_alias_cache.get(variant)
            self._city_alias_cache[variant] = canonical_norm
            if isinstance(session_aliases, dict):
                session_aliases[variant] = canonical_norm
            if previous == canonical_norm:
                continue
            if self._telemetry:
                try:
                    scope = "session" if isinstance(session_aliases, dict) else "global"
                    self._telemetry.record_city_alias(
                        alias=variant,
                        canonical=canonical_norm,
                        scope=scope,
                        root_alias=root_alias,
                    )
                except Exception:
                    pass

    def _clean_city_string(self, value: Any) -> Optional[str]:
        if not value:
            return None
        text = str(value).strip()
        if not text:
            return None
        text = re.sub(r"\s+", "", text)
        if not text:
            return None
        return text

    def _normalize_city_tokens(self, text: str) -> Optional[str]:
        candidate = text.strip()
        if not candidate:
            return None
        candidate = candidate.replace("·", "")

        ascii_like = bool(re.fullmatch(r"[A-Za-z]+", candidate))
        if ascii_like:
            normalized = candidate.lower()
            if normalized.endswith("city") and len(normalized) > 4:
                normalized = normalized[:-4]
            return normalized or None

        # 处理常见行政区后缀，尽量保留主体名称
        suffixes = (
            "特别行政区",
            "自治州",
            "地区",
            "新区",
            "市辖区",
            "市区",
        )
        for suffix in suffixes:
            if candidate.endswith(suffix) and len(candidate) > len(suffix):
                candidate = candidate[: -len(suffix)]
                break
        if len(candidate) > 1 and candidate.endswith("市"):
            candidate = candidate[:-1]
        return candidate or text

    def _check_resilience_block(self, tool_full_name: str) -> Optional[Dict[str, Any]]:
        if not self._resilience_enabled:
            return None
        if tool_full_name in self._resilience_exempt:
            return None
        now = time.time()
        expiry = self._resilience_state.get(tool_full_name)
        if expiry is not None:
            if now < expiry:
                return {
                    "success": False,
                    "error_type": "RESILIENCE_HOLD",
                    "error": f"工具 {tool_full_name} 正在冷却期内，暂不重试。",
                    "cooldown": max(0, int(expiry - now)),
                }
            self._resilience_state.pop(tool_full_name, None)
        if not self._telemetry:
            return None
        stats = self._telemetry.should_circuit_break(
            tool_full_name,
            threshold=self._resilience_threshold,
            window=self._resilience_window,
            minimum_failures=self._resilience_min_failures,
        )
        if not stats.get("should_trip"):
            return None
        cooldown_expiry = now + self._resilience_cooldown
        self._resilience_state[tool_full_name] = cooldown_expiry
        failures = stats.get("failures", 0)
        total = stats.get("total", 0)
        return {
            "success": False,
            "error_type": "RESILIENCE_HOLD",
            "error": (
                f"工具 {tool_full_name} 最近 {failures}/{total} 次调用失败，已进入冷却窗口，"
                "将使用备选策略或延后重试。"
            ),
            "cooldown": self._resilience_cooldown,
            "stats": stats,
        }


    async def post_process(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Apply configured fallbacks, context writers and parallel verification."""
        profile = self._tool_profiles.get(tool_full_name)
        if not profile:
            return result

        signature = self._make_signature(tool_full_name, tool_args)
        updated = await self._apply_fallbacks(tool_full_name, tool_args, result, plan_metadata or {}, session_context)
        bundle = await self._apply_parallel(tool_full_name, tool_args, updated)
        cooldown_signature = None
        if bundle is not None:
            updated = dict(updated)
            updated.setdefault("attachments", {})["parallel_bundle"] = bundle
            updated, cooldown_signature = self._adopt_parallel_success(tool_full_name, tool_args, updated, bundle)
        self._apply_context(tool_full_name, tool_args, updated, session_context, plan_metadata or {})
        if cooldown_signature and self._cooldown_seconds > 0:
            self._cooldown_cache[cooldown_signature] = time.time()
        elif updated.get('success') and signature in self._cooldown_cache:
            self._cooldown_cache.pop(signature, None)
        if updated.get('success'):
            self._completed_signatures.add(signature)
        return updated

    # ------------------------------------------------------------------
    # Preflight helpers
    # ------------------------------------------------------------------
    def prepare_invocation(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        session_context: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """在正式调用前，根据策略预校验并补齐参数。"""
        args = dict(tool_args or {})
        profile = self._tool_profiles.get(tool_full_name) or {}
        resilience_block = self._check_resilience_block(tool_full_name)
        if resilience_block is not None:
            return args, resilience_block
        handler_name = profile.get("preflight")
        if not handler_name:
            return args, None
        handler = getattr(self, f"_preflight_{handler_name}", None)
        if not handler:
            return args, None
        try:
            config = profile.get("preflight_config") if isinstance(profile.get("preflight_config"), dict) else {}
            return handler(tool_full_name, args, session_context, config)
        except Exception:
            return args, None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _load_config(self, config_path: Optional[Path]) -> Dict[str, Any]:
        path = config_path or self.DEFAULT_CONFIG_PATH
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except json.JSONDecodeError:
            return {}

    async def _apply_fallbacks(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        plan_metadata: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        profile = self._tool_profiles.get(tool_full_name) or {}
        handlers: List[str] = profile.get("fallbacks", [])
        current = result
        for handler_name in handlers:
            handler = getattr(self, f"_fallback_{handler_name}", None)
            if not handler:
                continue
            current = await handler(tool_full_name, tool_args, current, plan_metadata, session_context)
        return current

    def _apply_context(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Dict[str, Any],
    ) -> None:
        profile = self._tool_profiles.get(tool_full_name) or {}
        handlers: List[str] = profile.get("context_handlers", [])
        for handler_name in handlers:
            handler = getattr(self, f"_context_{handler_name}", None)
            if handler:
                handler(tool_full_name, tool_args, result, session_context, plan_metadata)

    async def _apply_parallel(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        profile = self._tool_profiles.get(tool_full_name) or {}
        entries: List[Dict[str, Any]] = profile.get("parallel_verification", [])
        if not entries:
            return None

        primary_server, primary_tool = self._split_tool_name(tool_full_name)
        aggregated: List[Dict[str, Any]] = [
            {
                "server": primary_server,
                "tool": primary_tool,
                "args": tool_args,
                "result": result,
                "type": "primary",
            }
        ]
        execution_log: List[str] = [f"🔍 执行主查询: {primary_server}.{primary_tool}"]
        if result.get("success"):
            execution_log.append("  ✅ 主查询成功")
        else:
            execution_log.append(f"  ❌ 主查询失败: {result.get('error', 'Unknown error')}")

        for entry in entries:
            target_full = entry.get("target")
            if not target_full or "__" not in target_full:
                continue
            mapper_name = entry.get("arg_mapper")
            mapper = getattr(self, f"_map_args_{mapper_name}", None)
            mapped_args = mapper(tool_args) if mapper else tool_args
            if not mapped_args:
                execution_log.append(f"  ⚠️  参数映射失败，跳过 {target_full}")
                continue
            target_server, target_tool = self._split_tool_name(target_full)
            execution_log.append(f"🔍 并行验证查询: {target_server}.{target_tool}")
            verification = await self.mcp_manager.call_tool(target_server, target_tool, mapped_args)
            if verification.get("success"):
                execution_log.append("  ✅ 验证查询成功")
                verification_signature = self._make_signature(target_full, mapped_args)
                self._completed_signatures.add(verification_signature)
            else:
                execution_log.append(f"  ❌ 验证查询失败: {verification.get('error', 'Unknown error')}")
            aggregated.append(
                {
                    "server": target_server,
                    "tool": target_tool,
                    "args": mapped_args,
                    "result": verification,
                    "type": "verification",
                }
            )

        for item in aggregated:
            item["execution_log"] = list(execution_log)
        return self._integrate_parallel_results(aggregated, tool_args)

    # ------------------------------------------------------------------
    # Preflight handlers
    # ------------------------------------------------------------------
    def _preflight_transit_coordinates(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        session_context: Dict[str, Any],
        config: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        args = dict(tool_args or {})
        server, tool = self._split_tool_name(tool_full_name)
        if server != "amap" or tool != "maps_direction_transit_integrated":
            return args, None

        def _is_latlng(value: Any) -> bool:
            if not isinstance(value, str) or "," not in value:
                return False
            try:
                lng, lat = value.split(",", 1)
                float(lng.strip())
                float(lat.strip())
                return True
            except Exception:
                return False

        if not _is_latlng(args.get("origin")) or not _is_latlng(args.get("destination")):
            geo_cache = session_context.get("geo_cache", {}) if isinstance(session_context, dict) else {}
            if isinstance(geo_cache, dict):
                origin_ctx = geo_cache.get("origin", {}) if isinstance(geo_cache.get("origin"), dict) else {}
                dest_ctx = geo_cache.get("destination", {}) if isinstance(geo_cache.get("destination"), dict) else {}
                origin_fix = origin_ctx.get("location")
                dest_fix = dest_ctx.get("location")
                if _is_latlng(origin_fix) and not _is_latlng(args.get("origin")):
                    args["origin"] = origin_fix
                if _is_latlng(dest_fix) and not _is_latlng(args.get("destination")):
                    args["destination"] = dest_fix
        if not _is_latlng(args.get("origin")) or not _is_latlng(args.get("destination")):
            return args, {
                "success": False,
                "error": "缺少出发/目的地坐标，请先通过地理查询或详情获取坐标后再规划公交路径",
                "error_type": "MISSING_COORDINATES",
            }

        same_only = bool(config.get("same_city_only"))
        if same_only:
            origin_city = self.normalize_city_value(args.get("city"))
            dest_city = self.normalize_city_value(args.get("cityd"))
            if origin_city and dest_city and origin_city != dest_city:
                return args, {
                    "success": False,
                    "error": f"公交路径仅支持同城规划：{origin_city} ≠ {dest_city}。请改用跨城交通或拆分行程。",
                    "error_type": "TRANSIT_CROSS_CITY_BLOCKED",
                    "from_city": origin_city,
                    "to_city": dest_city,
                }

        max_km = config.get("max_distance_km")
        if isinstance(max_km, (int, float)) and float(max_km) > 0:
            try:
                origin_lng, origin_lat = (float(v.strip()) for v in args["origin"].split(",", 1))
                dest_lng, dest_lat = (float(v.strip()) for v in args["destination"].split(",", 1))
                from math import radians, sin, cos, asin, sqrt

                def _haversine(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
                    r = 6371.0
                    dlat = radians(lat2 - lat1)
                    dlon = radians(lng2 - lng1)
                    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
                    c = 2 * asin(sqrt(a))
                    return r * c

                distance = _haversine(origin_lng, origin_lat, dest_lng, dest_lat)
                if distance > float(max_km):
                    return args, {
                        "success": False,
                        "error": f"公交路径距离超出限制（{distance:.1f} km > {float(max_km):.1f} km），请使用其他交通方式。",
                        "error_type": "TRANSIT_DISTANCE_EXCEEDED",
                        "distance_km": distance,
                        "limit_km": float(max_km),
                    }
            except Exception:
                pass

        return args, None

    # ------------------------------------------------------------------
    # Fallback handlers
    # ------------------------------------------------------------------
    async def _fallback_station_code_city(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        plan_metadata: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Enhance station code lookup results by querying individual names when needed."""
        payload = result.get("result")
        success = result.get("success")
        payload_names: Set[str] = set(payload.keys()) if isinstance(payload, dict) else set()
        # 从 geo_cache 提取 district（如 “曲阜市”→“曲阜”）作为候选
        district_candidates: List[str] = []
        try:
            geo_cache = session_context.get("geo_cache", {}) if isinstance(session_context, dict) else {}
            for key in ("destination", "origin"):
                entry = geo_cache.get(key) if isinstance(geo_cache, dict) else None
                if isinstance(entry, dict):
                    district = entry.get("district") or (entry.get("raw") or {}).get("district")
                    if isinstance(district, str) and district:
                        nm = self.normalize_city_value(district, session_context)
                        if nm and nm not in district_candidates:
                            district_candidates.append(nm)
        except Exception:
            pass
        if success and isinstance(payload, dict):
            missing: List[str] = []
            for name, info in payload.items():
                if isinstance(info, dict) and info.get("error"):
                    missing.append(name)
            need_augment = [n for n in district_candidates if n not in payload_names]
            if payload and not missing and not need_augment:
                return result
        elif isinstance(payload, str) and ("未检索到" in payload or "未找到" in payload):
            missing = []
        else:
            missing = []

        names_arg = tool_args.get("citys")
        candidates: List[str]
        if isinstance(names_arg, str) and names_arg:
            candidates = [name.strip() for name in names_arg.split("|") if name.strip()]
        else:
            candidates = []
        if success and isinstance(payload, dict) and payload:
            candidates.extend([name for name, info in payload.items() if isinstance(info, dict) and info.get("error")])
        for n in district_candidates:
            if n and n not in candidates and n not in payload_names:
                candidates.append(n)
        candidates = list(dict.fromkeys(candidates))
        if not candidates:
            return result

        aggregated_payload: Dict[str, Any] = {}
        attempts: List[Dict[str, Any]] = []
        combined_latency = result.get("response_time") or 0.0
        latest_timestamp = result.get("timestamp")
        failure_snapshot: Optional[Dict[str, Any]] = None

        for name in candidates:
            single_args = {"stationNames": name}
            attempts.append(single_args)
            attempt_result = await self.mcp_manager.call_tool("12306", "get-station-code-by-names", single_args)
            if attempt_result.get("success"):
                payload_block = attempt_result.get("result")
                if isinstance(payload_block, dict):
                    aggregated_payload.update(payload_block)
                combined_latency += attempt_result.get("response_time") or 0.0
                latest_timestamp = attempt_result.get("timestamp") or latest_timestamp
                fallback_signature = self._make_signature("12306__get-station-code-by-names", single_args)
                self._completed_signatures.add(fallback_signature)
            else:
                failure_snapshot = attempt_result

        if aggregated_payload:
            merged_payload: Dict[str, Any] = {}
            if isinstance(payload, dict):
                for key, info in payload.items():
                    if isinstance(info, dict) and not info.get("error"):
                        merged_payload[key] = info
            merged_payload.update(aggregated_payload)
            enhanced = dict(result)
            enhanced["success"] = True
            enhanced["result"] = merged_payload
            enhanced["intelligent_fallback"] = True
            enhanced["fallback_reason"] = "STATION_CODE_CITY_LOOKUP_INCOMPLETE"
            enhanced["fallback_source"] = "12306__get-station-code-by-names"
            enhanced["fallback_args"] = {"names": candidates}
            enhanced["fallback_attempts"] = attempts
            unresolved = [name for name in candidates if name not in merged_payload]
            if unresolved:
                enhanced["unresolved_names"] = unresolved
            enhanced["response_time"] = round(combined_latency, 4)
            enhanced["timestamp"] = latest_timestamp or result.get("timestamp")
            return enhanced

        if failure_snapshot:
            failure = dict(failure_snapshot)
        else:
            failure = dict(result)
        failure.setdefault("success", False)
        failure["fallback_attempted"] = True
        failure["fallback_reason"] = "STATION_CODE_CITY_LOOKUP_INCOMPLETE"
        failure["fallback_source"] = "12306__get-station-code-by-names"
        failure["fallback_args"] = {"names": candidates}
        return failure

    async def _fallback_geo_common_sense(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        plan_metadata: Dict[str, Any],
        session_context: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        profile = self._tool_profiles.get(tool_full_name) or {}
        original_query = str(tool_args.get("address") or tool_args.get("keywords") or "").strip()

        baseline = result
        run_fallback = False
        if result.get("success"):
            validated = self._validate_geo_result_with_common_sense(
                tool_args,
                plan_metadata,
                result,
                session_context,
            )
            if validated.get("success"):
                needs_disambiguation = False
                if _looks_like_poi_name(original_query):
                    needs_disambiguation = True
                else:
                    expected_city = self.normalize_city_value(
                        tool_args.get("city") or plan_metadata.get("expected_city"),
                        session_context,
                    )
                    candidate_city = None
                    payload = validated.get("result") or {}
                    if isinstance(payload, dict):
                        results_block = payload.get("results")
                        if isinstance(results_block, list) and results_block:
                            primary = results_block[0]
                            if isinstance(primary, dict):
                                candidate_city = self.normalize_city_value(
                                    primary.get("city") or primary.get("district"),
                                    session_context,
                                )
                        elif payload.get("city"):
                            candidate_city = self.normalize_city_value(payload.get("city"), session_context)
                    if expected_city and candidate_city and expected_city != candidate_city:
                        needs_disambiguation = True

                if not needs_disambiguation:
                    return validated

                baseline = validated
                run_fallback = True
            baseline = validated
            run_fallback = True
        else:
            baseline = dict(result)
            baseline.setdefault("error_type", result.get("error_type") or "GEO_PRIMARY_FAILURE")
            baseline.setdefault("error", result.get("error") or "GEO_PRIMARY_FAILURE")
            run_fallback = True

        if not run_fallback:
            return baseline

        fallback_args = self._make_geo_text_search_args(original_query, tool_args, plan_metadata)
        if not fallback_args:
            return baseline

        expectation = self._collect_geo_expectation(tool_args, plan_metadata, original_query)
        structured = await self._structured_geo_filter(fallback_args, expectation, profile)

        attachments: Dict[str, Any] = {
            "text_search_args": fallback_args,
            "structured_status": structured.get("status"),
        }
        if structured.get("text_result"):
            attachments["text_search_result"] = structured["text_result"].get("result")
        if structured.get("error"):
            attachments["structured_error"] = structured.get("error")

        status = structured.get("status")
        if status == "matched":
            candidate = structured.get("candidate") or {}
            candidate, refine_meta = await self._refine_candidate_location(candidate, expectation)
            if refine_meta:
                attachments.setdefault("detail_refine", refine_meta)
            metadata = structured.get("metadata") or {}
            if metadata:
                attachments["structured_decision"] = metadata
            reason = baseline.get("error") or structured.get("reason") or "STRUCTURED_FILTER_MATCH"
            strategy = structured.get("strategy") or "structured_filter"
            return self._build_geo_result_from_detail(baseline, candidate, strategy, reason, attachments)

        candidates = structured.get("candidates") if status == "candidates" else []
        if candidates:
            refined_candidates = []
            refine_notes = []
            for cand in candidates:
                updated_cand, refine_meta = await self._refine_candidate_location(cand, expectation)
                refined_candidates.append(updated_cand)
                if refine_meta:
                    refine_notes.append(refine_meta)
            candidates = refined_candidates
            attachments["structured_candidates"] = [self._compress_geo_candidate(c) for c in candidates]
            if refine_notes:
                attachments["detail_refine_candidates"] = refine_notes

        geo_policy = profile.get("llm_disambiguation") or {}
        if status == "candidates" and candidates and self._llm_manager and geo_policy.get("enabled", True):
            selected, llm_meta = await self._llm_geo_select(original_query, expectation, candidates, geo_policy)
            attachments["llm_decision"] = llm_meta
            if selected:
                reason = baseline.get("error") or "LLM_DISAMBIGUATION_SUCCESS"
                return self._build_geo_result_from_detail(baseline, selected, "llm_disambiguation", reason, attachments)

        failure = dict(baseline)
        failure["fallback_attempted"] = True
        failure["fallback_source"] = "amap__maps_text_search"
        failure["fallback_args"] = fallback_args
        if failure.get("error_type") not in {"GEO_COMMON_SENSE_FAILURE", "GEO_PRIMARY_FAILURE"}:
            failure["error_type"] = failure.get("error_type") or "GEO_FALLBACK_UNRESOLVED"
        failure.setdefault("error", "GEO_FALLBACK_UNRESOLVED")
        if attachments:
            failure.setdefault("attachments", {})["geo_fallback"] = attachments
        return failure

    def _make_geo_text_search_args(
        self,
        original_query: str,
        tool_args: Dict[str, Any],
        plan_metadata: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        keywords = str(tool_args.get("address") or tool_args.get("keywords") or original_query or "").strip()
        if not keywords:
            return None
        args: Dict[str, Any] = {"keywords": keywords}
        city = tool_args.get("city")
        if city:
            args["city"] = city
            args["citylimit"] = bool(plan_metadata.get("force_citylimit"))
        else:
            args["citylimit"] = False
        return args



    async def _refine_candidate_location(self, candidate: Dict[str, Any], expectation: Dict[str, Any]) -> tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        if not isinstance(candidate, dict):
            return candidate, None
        detail_entry = candidate.get("detail_entry")
        if not isinstance(detail_entry, dict):
            return candidate, None
        address = detail_entry.get("formatted_address") or detail_entry.get("address")
        if not isinstance(address, str) or len(address.strip()) < 4:
            return candidate, None
        refine_args: Dict[str, Any] = {"address": address.strip()}
        expected_city = expectation.get("expected_city")
        if expected_city:
            refine_args["city"] = expected_city
        refine_profile = self._tool_profiles.get("amap__maps_geo", {})
        min_delta = refine_profile.get("detail_refine_min_delta_km", 0.3)
        max_delta = refine_profile.get("detail_refine_max_delta_km")
        require_city_match = bool(refine_profile.get("detail_refine_require_city_match"))
        only_when_missing = bool(refine_profile.get("detail_refine_only_when_missing"))
        try:
            min_delta = float(min_delta)
        except (TypeError, ValueError):
            min_delta = 0.3
        try:
            max_delta = float(max_delta) if max_delta is not None else None
        except (TypeError, ValueError):
            max_delta = None

        if only_when_missing and isinstance(candidate.get("location"), str):
            return candidate, {"status": "geo_refine_skipped_existing_location"}
        try:
            refine_result = await self.mcp_manager.call_tool("amap", "maps_geo", refine_args)
        except Exception as exc:
            return candidate, {"status": "geo_refine_exception", "error": repr(exc)}
        if not refine_result.get("success"):
            return candidate, {"status": "geo_refine_failed", "error": refine_result.get("error") or refine_result.get("error_type")}
        payload = refine_result.get("result") or {}
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list) or not results:
            return candidate, {"status": "geo_refine_empty"}
        best = results[0]
        new_location = best.get("location") if isinstance(best, dict) else None
        if not isinstance(new_location, str) or not new_location.strip():
            return candidate, {"status": "geo_refine_missing_location"}
        old_location = candidate.get("location") if isinstance(candidate.get("location"), str) else None
        distance = self._distance_between_locations(old_location, new_location) if old_location else None
        expected_city_norm = self.normalize_city_value(expectation.get("expected_city"))
        new_city_norm = None
        if isinstance(best, dict):
            for key in ("city", "cityname", "district", "adname", "pname"):
                value = self.normalize_city_value(best.get(key))
                if value:
                    new_city_norm = value
                    break

        def _cities_match(expected: Optional[str], actual: Optional[str]) -> bool:
            if not expected or not actual:
                return False
            if expected == actual:
                return True
            return expected in actual or actual in expected

        if require_city_match and expected_city_norm and not _cities_match(expected_city_norm, new_city_norm):
            return candidate, {
                "status": "geo_refine_city_mismatch",
                "expected_city": expected_city_norm,
                "candidate_city": new_city_norm,
            }

        if distance is not None and distance < min_delta:
            return candidate, {"status": "geo_refine_distance_below_threshold", "distance": distance}
        if distance is not None and max_delta is not None and distance > max_delta:
            return candidate, {
                "status": "geo_refine_distance_above_threshold",
                "distance": distance,
                "threshold": max_delta,
            }
        refined = dict(candidate)
        refined["location"] = new_location
        if isinstance(best, dict):
            refined.setdefault("adcode", best.get("adcode") or best.get("citycode"))
        match_context = refined.get("match_context") if isinstance(refined.get("match_context"), dict) else {}
        match_context = dict(match_context)
        match_context["refined_by_detail"] = True
        if distance is not None:
            match_context["refined_distance_km"] = distance
        if new_city_norm:
            match_context["refined_city"] = new_city_norm
        refined["match_context"] = match_context
        refine_meta = {"status": "geo_refine_success", "distance": distance, "args": refine_args}
        return refined, refine_meta

    def _distance_between_locations(self, first: Optional[str], second: Optional[str]) -> Optional[float]:
        pt1 = self._parse_location(first)
        pt2 = self._parse_location(second)
        if not pt1 or not pt2:
            return None
        (lng1, lat1), (lng2, lat2) = pt1, pt2
        rad = math.radians
        dlat = rad(lat2 - lat1)
        dlng = rad(lng2 - lng1)
        a = math.sin(dlat / 2) ** 2 + math.cos(rad(lat1)) * math.cos(rad(lat2)) * math.sin(dlng / 2) ** 2
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
        return 6371.0 * c

    def _parse_location(self, value: Optional[str]) -> Optional[tuple[float, float]]:
        if not isinstance(value, str) or "," not in value:
            return None
        try:
            lng, lat = value.split(",", 1)
            return float(lng.strip()), float(lat.strip())
        except (ValueError, TypeError):
            return None
    def _collect_geo_expectation(
        self,
        tool_args: Dict[str, Any],
        plan_metadata: Dict[str, Any],
        original_query: str,
    ) -> Dict[str, Any]:
        slot_key = (plan_metadata or {}).get("slot_key")
        address_text = str(tool_args.get("address") or tool_args.get("keywords") or original_query or "")
        tokens = self._extract_geo_tokens(address_text)
        expected_city = self.normalize_city_value(tool_args.get("city") or plan_metadata.get("expected_city"))
        expected_adcode = None
        if plan_metadata.get("expected_adcode"):
            expected_adcode = str(plan_metadata.get("expected_adcode")).strip()
        return {
            "slot_key": slot_key,
            "address_text": address_text,
            "tokens": tokens,
            "expected_city": expected_city,
            "expected_adcode": expected_adcode,
        }

    async def _structured_geo_filter(
        self,
        fallback_args: Dict[str, Any],
        expectation: Dict[str, Any],
        profile: Dict[str, Any],
    ) -> Dict[str, Any]:
        policy = profile.get("llm_disambiguation") or {}
        limit_raw = policy.get("max_candidates") or profile.get("structured_filter", {}).get("max_candidates") or 5
        try:
            limit = max(1, min(int(limit_raw), 8))
        except Exception:
            limit = 5

        text_result = await self.mcp_manager.call_tool("amap", "maps_text_search", fallback_args)
        if not text_result.get("success"):
            return {
                "status": "error",
                "text_result": text_result,
                "error": text_result.get("error") or text_result.get("error_type"),
            }

        payload = text_result.get("result") or {}
        pois = payload.get("pois")
        if not isinstance(pois, list) or not pois:
            return {"status": "no_candidates", "text_result": text_result}

        trimmed = [p for p in pois if isinstance(p, dict)][:limit]
        detail_inputs = []
        for poi in trimmed:
            poi_id = poi.get("id") or poi.get("poiId") or poi.get("poiid")
            if not poi_id:
                continue
            detail_inputs.append((poi, {"id": poi_id}))

        candidates: List[Dict[str, Any]] = []
        if detail_inputs:
            tasks = [self.mcp_manager.call_tool("amap", "maps_search_detail", args) for _, args in detail_inputs]
            detail_results = await asyncio.gather(*tasks, return_exceptions=True)
            for (poi, _), raw in zip(detail_inputs, detail_results):
                if isinstance(raw, Exception):
                    detail_result = {"success": False, "error_type": "CLIENT_EXCEPTION", "error": repr(raw)}
                else:
                    detail_result = raw
                candidate = self._build_candidate_snapshot(poi, detail_result, expectation)
                if candidate.get("match") and candidate.get("location"):
                    return {
                        "status": "matched",
                        "candidate": candidate,
                        "strategy": "structured_filter",
                        "reason": "STRUCTURED_CITY_MATCH",
                        "metadata": {"detail_success": detail_result.get("success")},
                        "text_result": text_result,
                    }
                candidates.append(candidate)
        else:
            for poi in trimmed:
                candidates.append(self._build_candidate_snapshot(poi, None, expectation))

        return {"status": "candidates", "candidates": candidates, "text_result": text_result}

    def _build_candidate_snapshot(
        self,
        poi: Dict[str, Any],
        detail_result: Optional[Dict[str, Any]],
        expectation: Dict[str, Any],
    ) -> Dict[str, Any]:
        detail_entry = None
        detail_payload = None
        if isinstance(detail_result, dict):
            detail_payload = detail_result.get("result")
            if detail_result.get("success"):
                detail_entry = self._extract_detail_entry(detail_payload)

        candidate_id = poi.get("id") or poi.get("poiId") or poi.get("poiid")
        if candidate_id is not None:
            candidate_id = str(candidate_id)

        location = None
        if isinstance(detail_entry, dict):
            location = detail_entry.get("location")
        if not location and isinstance(poi.get("location"), str):
            location = poi.get("location")

        city = None
        for source in (detail_entry, poi):
            if isinstance(source, dict):
                for key in ("city", "cityname", "district", "adname", "pname"):
                    value = self.normalize_city_value(source.get(key))
                    if value:
                        city = value
                        break
            if city:
                break

        adcode = None
        if isinstance(detail_entry, dict):
            adcode = detail_entry.get("adcode") or detail_entry.get("citycode")
        if not adcode:
            adcode = poi.get("adcode")

        address = None
        if isinstance(detail_entry, dict):
            address = detail_entry.get("formatted_address") or detail_entry.get("address")
        if not address:
            address = poi.get("address")

        match, match_context = self._detail_matches_expectation(detail_entry, poi, expectation)
        confidence = 0.9 if match_context.get("city_match") else (0.5 if location else 0.2)

        return {
            "id": candidate_id,
            "name": (detail_entry.get("name") if isinstance(detail_entry, dict) else None) or poi.get("name"),
            "address": address,
            "city": city,
            "adcode": adcode,
            "location": location,
            "type": (detail_entry.get("type") if isinstance(detail_entry, dict) else None) or poi.get("type"),
            "detail_entry": detail_entry,
            "detail_payload": detail_payload if isinstance(detail_payload, dict) else None,
            "detail_result": detail_result if isinstance(detail_result, dict) else None,
            "text_entry": poi,
            "match": match,
            "match_context": match_context,
            "confidence": confidence,
        }

    def _extract_detail_entry(self, payload: Any) -> Optional[Dict[str, Any]]:
        if isinstance(payload, dict):
            pois = payload.get("pois")
            if isinstance(pois, list) and pois:
                first = pois[0]
                if isinstance(first, dict):
                    return first
            if payload.get("location"):
                return payload
        return None

    def _detail_matches_expectation(
        self,
        detail_entry: Optional[Dict[str, Any]],
        poi_entry: Dict[str, Any],
        expectation: Dict[str, Any],
    ) -> Tuple[bool, Dict[str, Any]]:
        reasons: List[str] = []
        candidate_city = None
        for source in (detail_entry, poi_entry):
            if isinstance(source, dict):
                for key in ("city", "cityname", "district", "adname", "pname"):
                    value = self.normalize_city_value(source.get(key))
                    if value:
                        candidate_city = value
                        break
            if candidate_city:
                break

        expected_city = expectation.get("expected_city")
        city_match = False
        if expected_city and candidate_city:
            if candidate_city == expected_city or expected_city in candidate_city or candidate_city in expected_city:
                reasons.append("city_match")
                city_match = True

        combined_fields: List[str] = []
        for source in (detail_entry, poi_entry):
            if isinstance(source, dict):
                combined_fields.extend([
                    source.get("name"),
                    source.get("address"),
                    source.get("formatted_address"),
                    source.get("type"),
                    source.get("pname"),
                    source.get("adname"),
                ])

        address_text = expectation.get("address_text")
        address_match = False
        expected_norm = self._normalize_compare_text(address_text)
        if expected_norm:
            for field in combined_fields:
                if isinstance(field, str):
                    if expected_norm in self._normalize_compare_text(field):
                        address_match = True
                        reasons.append("address_match")
                        break

        combined_text = " ".join(str(field) for field in combined_fields if isinstance(field, str))
        token_hit = None
        for token in expectation.get("tokens") or []:
            if token and token in combined_text:
                reasons.append(f"token:{token}")
                token_hit = token
                break

        return bool(reasons), {
            "candidate_city": candidate_city,
            "reasons": reasons,
            "token_match": token_hit,
            "city_match": city_match,
            "address_match": address_match,
        }

    def _city_relaxed_match(
        self,
        expected_city: str,
        primary: Dict[str, Any],
        payload: Dict[str, Any],
    ) -> Tuple[bool, Dict[str, Any]]:
        if not expected_city or not isinstance(primary, dict):
            return False, {}

        fields: List[Tuple[str, str]] = []

        def _collect(source: Optional[Dict[str, Any]], prefix: str) -> None:
            if not isinstance(source, dict):
                return
            for key in ("name", "formatted_address", "address", "district", "adname", "pname", "city", "cityname"):
                value = source.get(key)
                if isinstance(value, str) and value.strip():
                    fields.append((f"{prefix}.{key}", value.strip()))

        _collect(primary, "primary")
        _collect(payload, "payload")

        raw_detail = primary.get("raw_detail") if isinstance(primary, dict) else None
        if isinstance(raw_detail, dict):
            _collect(raw_detail, "raw_detail")
        raw_text = primary.get("raw_text") if isinstance(primary, dict) else None
        if isinstance(raw_text, dict):
            _collect(raw_text, "raw_text")

        for field_name, text_value in fields:
            if expected_city in text_value:
                return True, {"matched_field": field_name}

        expected_tokens = self._extract_geo_tokens(expected_city)
        for field_name, text_value in fields:
            for token in expected_tokens or []:
                if token and token in text_value:
                    return True, {"matched_field": field_name, "matched_token": token}

        return False, {}


    def _extract_geo_tokens(self, text: Optional[str]) -> List[str]:
        if not text:
            return []
        tokens: List[str] = []
        seen: Set[str] = set()

        def _append(token: Optional[str]) -> None:
            if not token:
                return
            if token in seen:
                return
            seen.add(token)
            tokens.append(token)

        value = str(text)
        for match in re.findall(r"[一-龥]{2,6}", value):
            _append(match)
        for match in re.findall(r"[0-9]+", value):
            _append(match)
        return tokens

    def _normalize_compare_text(self, value: Optional[str]) -> str:
        if value is None:
            return ""
        cleaned = re.sub(r"\s+", "", str(value))
        return cleaned.lower()

    def _compress_geo_candidate(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": candidate.get("id"),
            "name": candidate.get("name"),
            "address": candidate.get("address"),
            "city": candidate.get("city"),
            "adcode": candidate.get("adcode"),
            "location": candidate.get("location"),
            "confidence": candidate.get("confidence"),
            "match_context": candidate.get("match_context"),
        }

    def _build_geo_result_from_detail(
        self,
        original_result: Dict[str, Any],
        candidate: Dict[str, Any],
        strategy: str,
        reason: str,
        attachments: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        location = candidate.get("location")
        if not location:
            return original_result

        detail_entry = candidate.get("detail_entry") or {}
        text_entry = candidate.get("text_entry") or {}

        name = candidate.get("name")
        if not name and isinstance(detail_entry, dict):
            name = detail_entry.get("name")
        if not name and isinstance(text_entry, dict):
            name = text_entry.get("name")

        address = candidate.get("address")
        if not address and isinstance(detail_entry, dict):
            address = detail_entry.get("formatted_address") or detail_entry.get("address")
        if not address and isinstance(text_entry, dict):
            address = text_entry.get("address")

        city = candidate.get("city")
        if not city and isinstance(detail_entry, dict):
            city = self.normalize_city_value(detail_entry.get("city") or detail_entry.get("cityname"))
        if not city and isinstance(text_entry, dict):
            city = self.normalize_city_value(text_entry.get("city") or text_entry.get("cityname"))

        normalized = {
            "id": candidate.get("id"),
            "name": name,
            "location": location,
            "formatted_address": address,
            "address": address,
            "city": city,
            "adcode": candidate.get("adcode"),
            "source": strategy,
            "confidence": candidate.get("confidence"),
            "raw_detail": candidate.get("detail_payload"),
            "raw_text": text_entry,
        }

        payload = {
            "results": [normalized],
            "fallback_strategy": strategy,
        }

        updated = dict(original_result)
        updated["success"] = True
        updated["result"] = payload
        updated["fallback_used"] = True
        updated["fallback_source"] = strategy
        updated["fallback_reason"] = reason
        updated["selected_candidate"] = {
            "id": candidate.get("id"),
            "name": name,
            "city": city,
            "location": location,
            "adcode": candidate.get("adcode"),
            "confidence": candidate.get("confidence"),
        }
        updated.pop("error", None)
        updated.pop("error_details", None)
        updated.pop("error_type", None)
        if attachments:
            updated.setdefault("attachments", {})["geo_fallback"] = attachments
        return updated

    async def _llm_geo_select(
        self,
        original_query: str,
        expectation: Dict[str, Any],
        candidates: List[Dict[str, Any]],
        llm_cfg: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        manager = self._llm_manager
        if not manager:
            return None, {"status": "unavailable"}

        payload = {
            "query": original_query,
            "expected_city": expectation.get("expected_city"),
            "slot_key": expectation.get("slot_key"),
            "candidates": [
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "address": c.get("address"),
                    "city": c.get("city"),
                    "adcode": c.get("adcode"),
                    "location": c.get("location"),
                    "confidence": c.get("confidence"),
                    "match_context": c.get("match_context"),
                }
                for c in candidates
            ],
        }

        user_prompt = json.dumps(payload, ensure_ascii=False, indent=2)
        instruction = (
            "请根据候选POI信息选择最符合用户描述的地点。必须返回JSON，"
            "包含字段 selected_id(字符串或null)、selected_location(经纬度字符串或null)、confidence(0-1之间数字)、reason(简短中文)。"
        )

        try:
            response = await manager.structured_decision(
                system_prompt="你是地图定位分析助手，负责从候选POI中做出最合理的选择。",
                user_content=f"{instruction}\n{user_prompt}",
                temperature=float(llm_cfg.get("temperature", 0)),
            )
        except Exception as exc:
            return None, {"status": "error", "error": str(exc)}

        if not isinstance(response, dict):
            return None, {"status": "invalid_payload"}

        selected_id = response.get("selected_id") or response.get("id")
        confidence = response.get("confidence")
        if isinstance(confidence, str):
            try:
                confidence = float(confidence)
            except ValueError:
                confidence = None
        if not isinstance(confidence, (int, float)):
            confidence = 0.0

        threshold = float(llm_cfg.get("confidence_threshold", 0.6) or 0.0)
        meta = {
            "raw_response": response,
            "confidence": confidence,
            "threshold": threshold,
            "reason": response.get("reason"),
        }

        if not selected_id:
            meta["status"] = "no_selection"
            return None, meta

        candidate = next((c for c in candidates if c.get("id") == selected_id), None)
        if not candidate:
            meta["status"] = "id_not_found"
            return None, meta

        if confidence < threshold:
            meta["status"] = "low_confidence"
            return None, meta

        selected = dict(candidate)
        selected["confidence"] = confidence
        selected_location = response.get("selected_location")
        if isinstance(selected_location, str) and selected_location:
            selected["location"] = selected.get("location") or selected_location

        meta["status"] = "selected"
        return selected, meta


    # ------------------------------------------------------------------
    # Context handlers
    # ------------------------------------------------------------------
    def _context_store_geo_result(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Dict[str, Any],
    ) -> None:
        if not result.get("success"):
            return
        geo_cache = session_context.setdefault("geo_cache", {})
        slot_key = (plan_metadata or {}).get("slot_key")
        payload = result.get("result") or {}

        primary: Optional[Dict[str, Any]] = None
        entry: Optional[Dict[str, Any]] = None
        if isinstance(payload, dict):
            results_list = payload.get("results")
            if isinstance(results_list, list) and results_list:
                candidate = results_list[0]
                if isinstance(candidate, dict) and candidate.get("location"):
                    primary = candidate
                    raw_city = candidate.get("city") or candidate.get("district") or tool_args.get("city")
                    city = self.normalize_city_value(raw_city, session_context)
                    entry = {
                        "location": candidate.get("location"),
                        "name": candidate.get("name"),
                        "address": candidate.get("formatted_address") or candidate.get("address") or tool_args.get("address"),
                        "city": city,
                        "source": candidate.get("source") or "maps_geo",
                        "quality": "high",
                        "raw": candidate,
                    }
            elif payload.get("location"):
                primary = payload if isinstance(payload, dict) else None
                entry = {
                    "location": payload.get("location"),
                    "name": payload.get("name"),
                    "address": payload.get("formatted_address") or payload.get("address") or tool_args.get("address"),
                    "city": self.normalize_city_value(tool_args.get("city"), session_context),
                    "source": payload.get("source") or "maps_geo",
                    "quality": "high",
                    "raw": payload,
                }
        if not entry or not entry.get("location"):
            return

        validation_meta: Dict[str, Any] = {}
        attachments = result.get("attachments")
        if isinstance(attachments, dict):
            meta_candidate = attachments.get("geo_validation")
            if isinstance(meta_candidate, dict):
                validation_meta = meta_candidate

        fallback_source = result.get("fallback_source")
        if fallback_source:
            entry["source"] = fallback_source

        source = entry.get("source")
        if not source and isinstance(primary, dict):
            entry["source"] = primary.get("source") or "maps_geo"

        confidence_val: Optional[float] = None
        if isinstance(primary, dict):
            conf = primary.get("confidence")
            if isinstance(conf, (int, float)):
                confidence_val = float(conf)
        if confidence_val is None:
            conf = entry.get("confidence")
            if isinstance(conf, (int, float)):
                confidence_val = float(conf)
        if confidence_val is None:
            confidence_val = 0.9
        entry["confidence"] = confidence_val

        match_type = validation_meta.get("city_match")
        quality = entry.get("quality") or "high"
        if match_type == "soft":
            quality = "medium"
            cap = validation_meta.get("confidence_cap")
            try:
                cap_value = float(cap)
            except (TypeError, ValueError):
                cap_value = 0.6
            entry["confidence"] = min(entry["confidence"], cap_value)
        entry["quality"] = quality
        if validation_meta:
            entry.setdefault("validation", dict(validation_meta))

        min_conf = validation_meta.get("confidence_min")
        try:
            min_conf_value = float(min_conf)
        except (TypeError, ValueError):
            min_conf_value = 0.4
        if entry["confidence"] < min_conf_value:
            return

        existing = None
        if slot_key:
            existing = geo_cache.get(slot_key)
        else:
            key = tool_args.get("address") or tool_args.get("origin") or tool_args.get("destination")
            if key:
                existing = geo_cache.get(key)
        if existing and not self._should_replace_geo_entry(existing, entry):
            return
        if slot_key:
            geo_cache[slot_key] = entry
        else:
            key = tool_args.get("address") or tool_args.get("origin") or tool_args.get("destination")
            if key:
                geo_cache[key] = entry

    def _context_store_text_search_result(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Dict[str, Any],
    ) -> None:
        if not result.get("success"):
            return
        geo_cache = session_context.setdefault("geo_cache", {})
        payload = result.get("result") or {}
        pois = payload.get("pois")
        if not isinstance(pois, list) or not pois:
            return
        primary = pois[0]
        location = primary.get("location")
        if not location:
            return
        raw_city = primary.get("city") or tool_args.get("city")
        city = self.normalize_city_value(raw_city, session_context)
        entry = {
            "location": location,
            "name": primary.get("name"),
            "address": primary.get("address"),
            "city": city,
            "source": "maps_text_search",
            "quality": "medium",
            "confidence": 0.6,
            "raw": primary,
        }
        slot_key = (plan_metadata or {}).get("slot_key")
        if slot_key:
            existing = geo_cache.get(slot_key)
            if existing and not self._should_replace_geo_entry(existing, entry):
                return
            geo_cache[slot_key] = entry
        else:
            key = primary.get("name") or tool_args.get("keywords")
            if key:
                existing = geo_cache.get(key)
                if existing and not self._should_replace_geo_entry(existing, entry):
                    return
                geo_cache[key] = entry

    

    def _context_store_around_pois(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Dict[str, Any],
    ) -> None:
        """Persist around_search POIs for downstream detail/batch usage."""
        if not result.get("success"):
            return
        payload = result.get("result") or {}
        pois = payload.get("pois")
        if not isinstance(pois, list) or not pois:
            return
        compact: List[Dict[str, Any]] = []
        for p in pois[:10]:
            if not isinstance(p, dict):
                continue
            item = {
                "id": p.get("id"),
                "name": p.get("name"),
                "address": p.get("address"),
                "location": p.get("location"),
                "city": self.normalize_city_value(p.get("city") or tool_args.get("city"), session_context),
            }
            if item["id"]:
                compact.append(item)
        if not compact:
            return
        session_context.setdefault("poi_candidates", compact)
        session_context["poi_candidates"] = compact
        if tool_args.get("keywords"):
            session_context["poi_query"] = tool_args.get("keywords")
        if tool_args.get("location"):
            session_context["poi_anchor"] = tool_args.get("location")

    def _context_store_detail_snapshot(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Dict[str, Any],
    ) -> None:
        if not result.get("success"):
            return
        payload = result.get("result")
        if not isinstance(payload, dict):
            return
        detail_id = payload.get("id") or payload.get("poiId") or payload.get("poiid")
        if not detail_id:
            return
        cache = session_context.setdefault("detail_cache", {})
        if not isinstance(cache, dict):
            cache = {}
            session_context["detail_cache"] = cache
        plan_city = plan_metadata.get("city") if isinstance(plan_metadata, dict) else None
        snapshot = {
            "id": str(detail_id),
            "name": payload.get("name"),
            "address": payload.get("formatted_address") or payload.get("address"),
            "location": payload.get("location"),
            "city": payload.get("city") or payload.get("pname") or plan_city,
            "timestamp": result.get("timestamp"),
        }
        cache[str(detail_id)] = {k: v for k, v in snapshot.items() if v}
        history = session_context.get("detail_history")
        if not isinstance(history, dict):
            history = {}
            session_context["detail_history"] = history
        history[str(detail_id)] = {
            "last_seen": result.get("timestamp"),
            "source": plan_metadata.get("source") if isinstance(plan_metadata, dict) else None,
        }

    def _should_replace_geo_entry(self, existing: Optional[Dict[str, Any]], candidate: Dict[str, Any]) -> bool:
        def _rank(entry: Optional[Dict[str, Any]]) -> int:
            if not entry:
                return -1
            quality = entry.get("quality")
            rank_map = {"high": 3, "medium": 2, "unknown": 1, "missing": 0}
            return rank_map.get(str(quality), 1)
        return _rank(candidate) >= _rank(existing)

    def _context_store_station_codes(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Dict[str, Any],
    ) -> None:
        if not result.get("success"):
            return

        payload = result.get("result")
        if payload is None:
            return

        station_map = session_context.setdefault("station_codes", {})
        name_cache = station_map.setdefault(self._name_cache_key, {})
        city_cache = station_map.setdefault(self._city_cache_key, {})
        slot_key = (plan_metadata or {}).get("slot_key")

        records: List[Dict[str, str]] = []

        if isinstance(payload, list):
            for item in payload:
                if not isinstance(item, dict):
                    continue
                name = item.get("station_name") or item.get("station") or item.get("name")
                code = item.get("station_code") or item.get("code")
                if name and code:
                    norm_name = str(name).strip()
                    norm_code = str(code).strip()
                    if norm_name and norm_code:
                        records.append({"station_name": norm_name, "station_code": norm_code})
        elif isinstance(payload, dict):
            for item_key, item in payload.items():
                if not isinstance(item, dict):
                    continue
                if item.get("error"):
                    continue
                name = item.get("station_name") or item.get("name") or item.get("station") or item_key
                code = item.get("station_code") or item.get("code")
                if name and code:
                    norm_name = str(name).strip()
                    norm_code = str(code).strip()
                    if norm_name and norm_code:
                        records.append({"station_name": norm_name, "station_code": norm_code})

        if not records:
            return

        for record in records:
            name_cache[record["station_name"]] = record["station_code"]
            station_map.setdefault(record["station_name"], record["station_code"])

        city_arg = tool_args.get("city") or tool_args.get("citys")
        city_key = self.normalize_city_value(city_arg, session_context)
        if city_key:
            city_cache[city_key] = records

        assigned_slot = slot_key or self._infer_station_slot(city_key, session_context)
        if assigned_slot:
            self._assign_station_slot(station_map, assigned_slot, records, city_key)




    def _assign_station_slot(
        self,
        station_map: Dict[str, Any],
        slot_key: Optional[str],
        records: List[Dict[str, str]],
        city_key: Optional[str],
    ) -> None:
        if not slot_key:
            return

        existing = station_map.get(slot_key)
        if isinstance(existing, str) and existing.strip():
            return
        chosen = self._select_station_for_slot(records, city_key) if records else None
        if not chosen and records:
            chosen = records[0]
        if not chosen:
            return
        code = chosen.get("station_code")
        if not code:
            return
        station_map[slot_key] = code
        slot_meta = station_map.setdefault("_slot_meta", {})
        slot_meta[slot_key] = chosen
        label = chosen.get("station_name")
        if isinstance(label, str) and label.strip():
            station_map.setdefault(f"{slot_key}_station", label.strip())

    def _infer_station_slot(
        self,
        city_key: Optional[str],
        session_context: Dict[str, Any],
    ) -> Optional[str]:
        if not city_key or not isinstance(session_context, dict):
            return None
        geo_cache = session_context.get("geo_cache")
        if isinstance(geo_cache, dict):
            for slot in ("origin", "destination"):
                entry = geo_cache.get(slot)
                candidate_city = self._extract_geo_entry_city(entry)
                if candidate_city and self._city_matches(city_key, candidate_city):
                    return slot
        station_codes = session_context.get("station_codes")
        if isinstance(station_codes, dict):
            slot_meta = station_codes.get("_slot_meta")
            if isinstance(slot_meta, dict):
                for slot, meta in slot_meta.items():
                    candidate_city = None
                    if isinstance(meta, dict):
                        candidate_city = self.normalize_city_value(meta.get("station_name"), session_context)
                    if candidate_city and self._city_matches(city_key, candidate_city):
                        return slot
        return None

    def _extract_geo_entry_city(self, entry: Any) -> Optional[str]:
        if not isinstance(entry, dict):
            return None
        for key in ("city", "district", "adname", "pname", "name", "address"):
            value = entry.get(key)
            if isinstance(value, str):
                normalized = self.normalize_city_value(value)
                if normalized:
                    return normalized
        return None

    def _city_matches(self, target: str, candidate: str) -> bool:
        if not target or not candidate:
            return False
        return target == candidate or target in candidate or candidate in target

    def _select_station_for_slot(
        self,
        records: List[Dict[str, str]],
        city_key: Optional[str],
    ) -> Optional[Dict[str, str]]:
        if not records:
            return None
        if city_key:
            exact = next((r for r in records if r["station_name"] == city_key), None)
            if exact:
                return exact
            prefixed = [r for r in records if city_key in r["station_name"]]
            if prefixed:
                return prefixed[0]
        return records[0]

    def _context_store_weather_city(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        session_context: Dict[str, Dict[str, Any]],
        plan_metadata: Dict[str, Any],
    ) -> None:
        if not result.get('success'):
            return
        payload = result.get('result') or {}
        city = None
        if isinstance(payload, dict):
            city = payload.get('city') or None
        if not city and isinstance(tool_args, dict):
            city = tool_args.get('city')
        if city:
            # 规范化（去“市”后缀）
            if isinstance(city, str) and city.endswith('市') and len(city) > 1:
                city = city[:-1]
            session_context.setdefault('geo_cache', {})
            session_context['last_weather_city'] = city

    # ------------------------------------------------------------------
    # Argument mappers
    # ------------------------------------------------------------------
    def _map_args_geo_to_text(self, geo_args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        address = geo_args.get("address")
        if not address:
            return None
        text_args = {"keywords": address, "citylimit": False}
        if geo_args.get("city"):
            text_args["city"] = geo_args["city"]
            text_args["citylimit"] = True
        return text_args

    def _map_args_text_to_geo(self, text_args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        keywords = text_args.get("keywords")
        if not keywords:
            return None
        geo_args = {"address": keywords}
        if text_args.get("city"):
            geo_args["city"] = text_args["city"]
        return geo_args

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------
    def _split_tool_name(self, tool_full_name: str) -> Tuple[str, str]:
        server, tool = tool_full_name.split("__", 1)
        return server, tool

    def _integrate_parallel_results(self, results: List[Dict[str, Any]], original_args: Dict[str, Any]) -> Dict[str, Any]:
        overall_success = any(
            isinstance(entry.get("result"), dict) and entry["result"].get("success")
            for entry in results
        )
        integrated: Dict[str, Any] = {
            "success": overall_success,
            "parallel_verification": True,
            "query_info": {
                "original_args": original_args,
                "total_methods": len(results),
            },
            "results": {},
        }
        if results and isinstance(results[0].get("execution_log"), list):
            execution_log = results[0]["execution_log"]
            integrated["execution_summary"] = {
                "process": execution_log,
                "summary": f"共执行 {len(results)} 项查询，其中 {len([r for r in results if r.get('type') == 'primary'])} 个主查询",
            }
        for entry in results:
            key = f"{entry['server']}.{entry['tool']}"
            payload = entry.get("result", {})
            integrated["results"][key] = {
                "type": entry.get("type"),
                "success": payload.get("success"),
                "data": payload.get("result"),
                "error": payload.get("error"),
                "args_used": entry.get("args"),
                "error_type": payload.get("error_type"),
            }
        return integrated


    def _adopt_parallel_success(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        bundle: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        if result.get("success"):
            return result, None
        bundle_results = bundle.get("results", {})
        if not isinstance(bundle_results, dict):
            return result, None
        for key, entry in bundle_results.items():
            data = entry.get("data")
            if not entry.get("success") or data is None:
                continue
            key_label = str(key or "")
            if ".maps_text_search" in key_label or "__maps_text_search" in key_label:
                continue
            new_result = dict(result)
            new_result["success"] = True
            new_result["result"] = data
            new_result.pop("error", None)
            new_result.pop("error_details", None)
            new_result["error_type"] = None
            new_result["fallback_used"] = True
            new_result["fallback_source"] = key_label.replace(".", "__")
            previous_reason = result.get("error") or result.get("error_details") or result.get("error_type")
            if previous_reason:
                new_result["fallback_reason"] = previous_reason
            signature = self._make_signature(tool_full_name, tool_args)
            return new_result, signature
        return result, None

    def _validate_geo_result_with_common_sense(
        self,
        tool_args: Dict[str, Any],
        plan_metadata: Dict[str, Any],
        geo_result: Dict[str, Any],
        session_context: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        if not isinstance(geo_result, dict):
            return {
                "success": False,
                "error_type": "GEO_COMMON_SENSE_FAILURE",
                "error": "GEO_RESULT_INVALID",
                "original_result": geo_result,
            }
        if not geo_result.get("success"):
            return geo_result

        payload = geo_result.get("result")
        if not isinstance(payload, dict):
            failure = dict(geo_result)
            failure.update({
                "success": False,
                "error_type": "GEO_COMMON_SENSE_FAILURE",
                "error": "GEO_RESULT_INVALID_PAYLOAD",
                "original_result": geo_result,
            })
            return failure

        primary: Optional[Dict[str, Any]] = None
        results = payload.get("results")
        if isinstance(results, list) and results:
            first = results[0]
            if isinstance(first, dict):
                primary = first
        if primary is None and payload.get("location"):
            primary = payload
        if not isinstance(primary, dict):
            failure = dict(geo_result)
            failure.update({
                "success": False,
                "error_type": "GEO_COMMON_SENSE_FAILURE",
                "error": "GEO_RESULT_MISSING_PRIMARY",
                "original_result": geo_result,
            })
            return failure

        location = primary.get("location")
        if not isinstance(location, str) or not location.strip():
            failure = dict(geo_result)
            failure.update({
                "success": False,
                "error_type": "GEO_COMMON_SENSE_FAILURE",
                "error": "GEO_RESULT_MISSING_LOCATION",
                "original_result": geo_result,
            })
            return failure

        expected_city = self.normalize_city_value(
            tool_args.get("city") or plan_metadata.get("expected_city"),
            session_context,
        )
        candidate_city: Optional[str] = None
        for key in ("city", "cityname", "district", "adname", "pname"):
            candidate_city = self.normalize_city_value(primary.get(key), session_context)
            if candidate_city:
                break
        if not candidate_city:
            candidate_city = self.normalize_city_value(payload.get("city"), session_context)

        attachments = geo_result.setdefault("attachments", {})
        validation_meta = attachments.setdefault("geo_validation", {})
        if expected_city:
            validation_meta["expected_city"] = expected_city
        if candidate_city:
            validation_meta["candidate_city"] = candidate_city

        match_type = "unknown"
        if expected_city and candidate_city:
            if (
                candidate_city == expected_city
                or expected_city in candidate_city
                or candidate_city in expected_city
            ):
                match_type = "exact"
            else:
                relaxed, relaxed_meta = self._city_relaxed_match(expected_city, primary, payload)
                if relaxed:
                    match_type = "soft"
                    if relaxed_meta:
                        validation_meta.setdefault("notes", {}).setdefault("city_soft_match", relaxed_meta)
                else:
                    validation_meta["city_match"] = "mismatch"
                    failure = dict(geo_result)
                    failure.update({
                        "success": False,
                        "error_type": "GEO_COMMON_SENSE_FAILURE",
                        "error": f"定位结果城市({candidate_city}) 与期望城市({expected_city}) 不匹配",
                        "original_result": geo_result,
                    })
                    return failure
        elif expected_city:
            relaxed, relaxed_meta = self._city_relaxed_match(expected_city, primary, payload)
            if relaxed:
                match_type = "soft"
                if relaxed_meta:
                    validation_meta.setdefault("notes", {}).setdefault("city_soft_match", relaxed_meta)
        else:
            match_type = "exact"

        validation_meta["city_match"] = match_type
        if match_type == "soft":
            validation_meta["status"] = "relaxed"
        elif match_type == "exact":
            validation_meta["status"] = "exact"
        else:
            validation_meta["status"] = "unknown"

        return geo_result

    # ------------------------------------------------------------------
    # Shared utilities
    # ------------------------------------------------------------------
__all__ = ["ToolRuntimeCoordinator", "RepetitionPolicy"]

# Heuristic: detect POI-like names (config-driven)
def _looks_like_poi_name(text: Optional[str]) -> bool:
        if not text:
            return False
        t = str(text).strip()
        if not t:
            return False
        base_suffixes = (
            "站","大厦","集团","酒店","中心","广场","大学","医院","景区","公园","机场","车站","宾馆","公司","科技园","学校","小学","中学","幼儿园","学院","书城","博物馆","图书馆"
        )
        try:
            registry_suffixes = tuple(get_rules_registry().poi_suffixes() or ())
        except Exception:
            registry_suffixes = ()
        suffixes = {s for s in base_suffixes}
        for s in registry_suffixes:
            if isinstance(s, str):
                cleaned = s.strip()
                if cleaned:
                    suffixes.add(cleaned)
        return any(t.endswith(s) for s in suffixes) or len(t) <= 10
