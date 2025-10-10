from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Set
import re

from src.multi_mcp_manager import MultiMCPManager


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

    def __init__(self, mcp_manager: MultiMCPManager, config_path: Optional[Path] = None) -> None:
        self.mcp_manager = mcp_manager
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
    def completed_signatures(self) -> set[str]:
        """Expose a copy of tool signatures that already produced usable results."""
        return set(self._completed_signatures)

    def consume_completed_signatures(self) -> set[str]:
        """Return and clear signatures captured after successful tool invocations."""
        completed = set(self._completed_signatures)
        self._completed_signatures.clear()
        return completed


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
        updated = await self._apply_fallbacks(tool_full_name, tool_args, result, plan_metadata or {})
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
    ) -> Dict[str, Any]:
        profile = self._tool_profiles.get(tool_full_name) or {}
        handlers: List[str] = profile.get("fallbacks", [])
        current = result
        for handler_name in handlers:
            handler = getattr(self, f"_fallback_{handler_name}", None)
            if not handler:
                continue
            current = await handler(tool_full_name, tool_args, current, plan_metadata)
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
    # Fallback handlers
    # ------------------------------------------------------------------
    async def _fallback_station_code_city(
        self,
        tool_full_name: str,
        tool_args: Dict[str, Any],
        result: Dict[str, Any],
        plan_metadata: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Enhance station code lookup results by querying individual names when needed."""
        payload = result.get("result")
        success = result.get("success")
        if success and isinstance(payload, dict):
            missing: List[str] = []
            for name, info in payload.items():
                if isinstance(info, dict) and info.get("error"):
                    missing.append(name)
            if payload and not missing:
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
    ) -> Dict[str, Any]:
        original_query = tool_args.get("address") or tool_args.get("keywords") or ""
        validated = self._validate_geo_result_with_common_sense(original_query, result)
        if validated.get("success"):
            return validated
        if validated.get("error_type") != "GEO_COMMON_SENSE_FAILURE":
            return validated

        fallback_args = {"keywords": original_query, "citylimit": False}
        if "city" in tool_args:
            fallback_args["city"] = tool_args["city"]
            if plan_metadata.get("force_citylimit"):
                fallback_args["citylimit"] = True
        fallback_result = await self.mcp_manager.call_tool("amap", "maps_text_search", fallback_args)
        if fallback_result.get("success"):
            fallback_result["intelligent_fallback"] = True
            fallback_result["fallback_reason"] = validated.get("error")
            fallback_result["original_geo_result"] = validated.get("original_result")
            fallback_signature = self._make_signature("amap__maps_text_search", fallback_args)
            self._completed_signatures.add(fallback_signature)
            return fallback_result
        return validated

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
        entry: Optional[Dict[str, Any]] = None
        if isinstance(payload, dict):
            if isinstance(payload.get("results"), list) and payload["results"]:
                primary = payload["results"][0]
                location = primary.get("location")
                if location:
                    city = primary.get("city") or primary.get("district") or tool_args.get("city")
                    entry = {
                        "location": location,
                        "name": primary.get("name"),
                        "address": primary.get("formatted_address") or primary.get("address") or tool_args.get("address"),
                        "city": self._sanitize_city(city),
                        "source": "maps_geo",
                        "quality": "high",
                        "confidence": 0.9,
                        "raw": primary,
                    }
            elif payload.get("location"):
                entry = {
                    "location": payload.get("location"),
                    "city": self._sanitize_city(tool_args.get("city")),
                    "source": "maps_geo",
                    "quality": "high",
                    "confidence": 0.9,
                    "raw": payload,
                }
        if not entry or not entry.get("location"):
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
        city = primary.get("city") or tool_args.get("city")
        entry = {
            "location": location,
            "name": primary.get("name"),
            "address": primary.get("address"),
            "city": self._sanitize_city(city),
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
                "city": p.get("city") or tool_args.get("city"),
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
        city_key = self._sanitize_city(city_arg)
        if city_key:
            city_cache[city_key] = records

        if slot_key and slot_key not in station_map:
            chosen = self._select_station_for_slot(records, city_key)
            if chosen:
                station_map[slot_key] = chosen["station_code"]
                slot_meta = station_map.setdefault("_slot_meta", {})
                slot_meta[slot_key] = chosen

    def _sanitize_city(self, city: Any) -> Optional[str]:
        if not city:
            return None
        cleaned = str(city).strip()
        if not cleaned:
            return None
        if '|' in cleaned:
            cleaned = cleaned.split('|', 1)[0]
        suffixes = ('风景区', '景区', '园区', '校区', '新区')
        for suffix in suffixes:
            if cleaned.endswith(suffix):
                match = re.match(r'([一-龥]{2,6}?)[一-龥]*(?:风景区|景区|园区|校区|新区)$', cleaned)
                if match:
                    cleaned = match.group(1)
                else:
                    cleaned = cleaned[:-len(suffix)]
                break
        if cleaned.endswith('市') and len(cleaned) > 1:
            cleaned = cleaned[:-1]
        return cleaned or None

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
        if result.get('success'):
            return result, None
        bundle_results = bundle.get('results', {})
        if not isinstance(bundle_results, dict):
            return result, None
        for key, entry in bundle_results.items():
            if entry.get('success') and entry.get('data') is not None:
                new_result = dict(result)
                new_result['success'] = True
                new_result['result'] = entry.get('data')
                new_result.pop('error', None)
                new_result.pop('error_details', None)
                new_result['error_type'] = None
                new_result['fallback_used'] = True
                new_result['fallback_source'] = key.replace('.', '__')
                previous_reason = result.get('error') or result.get('error_details') or result.get('error_type')
                if previous_reason:
                    new_result['fallback_reason'] = previous_reason
                signature = self._make_signature(tool_full_name, tool_args)
                return new_result, signature
        return result, None

    def _validate_geo_result_with_common_sense(self, query: str, geo_result: Dict[str, Any]) -> Dict[str, Any]:
        if not geo_result.get("success") or not geo_result.get("result", {}).get("results"):
            return geo_result
        detected_province, expected_city, is_provincial = self._extract_province_and_institution(query)
        if not (detected_province and expected_city and is_provincial):
            return geo_result
        results = geo_result["result"]["results"]
        for result in results:
            if expected_city in result.get("city", ""):
                return geo_result
        return {
            "success": False,
            "error": f"地理常识验证失败: {detected_province}省级机构应位于{expected_city}",
            "error_type": "GEO_COMMON_SENSE_FAILURE",
            "original_result": geo_result,
            "validation_info": {
                "detected_province": detected_province,
                "expected_city": expected_city,
                "actual_cities": [r.get("city", "") for r in results],
            },
        }

    def _extract_province_and_institution(self, query: str) -> Tuple[Optional[str], Optional[str], bool]:
        import re

        province_patterns = {
            "河南": "郑州",
            "北京": "北京",
            "上海": "上海",
            "广东": "广州",
            "江苏": "南京",
            "浙江": "杭州",
            "山东": "济南",
            "四川": "成都",
            "湖北": "武汉",
            "湖南": "长沙",
            "陕西": "西安",
            "重庆": "重庆",
            "天津": "天津",
            "辽宁": "沈阳",
            "吉林": "长春",
            "黑龙江": "哈尔滨",
        }

        provincial_institutions = [
            "省政府",
            "省委",
            "省人大",
            "省政协",
            "省法院",
            "省检察院",
            "日报",
            "晚报",
            "电视台",
            "广播电台",
            "出版社",
            "大学",
            "省医院",
            "省博物馆",
            "省图书馆",
            "省体育馆",
        ]

        detected_province = None
        expected_city = None
        for province, capital in province_patterns.items():
            if province in query:
                detected_province = province
                expected_city = capital
                break

        is_provincial_institution = any(inst in query for inst in provincial_institutions)
        return detected_province, expected_city, is_provincial_institution


__all__ = ["ToolRuntimeCoordinator", "RepetitionPolicy"]
