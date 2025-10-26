from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from src.plan_manager import PlanManager
from src.commands import CommandRegistry


@dataclass(slots=True)
class PlanCriticDecision:
    plan: List[Dict[str, Any]]
    max_parallel: Optional[int] = None
    notes: List[str] = field(default_factory=list)
    adjustments: Dict[str, Any] = field(default_factory=dict)


class PlanCritic:
    """LLM-assisted critic that reshapes plan priorities and concurrency."""

    def __init__(
        self,
        llm_manager: Any,
        plan_manager: PlanManager,
        command_registry: CommandRegistry,
        *,
        max_parallel_ceiling: int = 8,
        priority_boost: float = 1.4,
        llm_temperature: float = 0.2,
    ) -> None:
        self._llm = llm_manager
        self._plan_manager = plan_manager
        self._commands = command_registry
        self._ceiling = max(1, max_parallel_ceiling)
        self._priority_boost = float(priority_boost)
        self._llm_temperature = float(llm_temperature)
        self._default_ceiling = self._ceiling
        self._default_priority_boost = self._priority_boost
        self._default_llm_temperature = self._llm_temperature

    async def evaluate(
        self,
        *,
        query: str,
        plan: Sequence[Dict[str, Any]],
        analysis: Optional[Dict[str, Any]] = None,
        session: Optional[Dict[str, Any]] = None,
        subgraph_outputs: Optional[Dict[str, Any]] = None,
    ) -> Optional[PlanCriticDecision]:
        normalized = [item for item in plan if isinstance(item, dict)]
        if not normalized:
            return None

        pending = [item for item in normalized if item.get("status") == self._plan_manager.STATUS_PENDING]
        failed = [item for item in normalized if item.get("status") == self._plan_manager.STATUS_FAILED]
        if not pending and not failed:
            return None

        llm_payload = await self._llm_recommendation(
            query=query,
            plan=pending,
            failed=failed,
            analysis=analysis or {},
            session=session or {},
            subgraph_outputs=subgraph_outputs or {},
        )
        adjustments = self._parse_llm_payload(llm_payload)
        heuristics = self._heuristic_adjustments(pending, failed)
        adjustments = self._merge_adjustments(adjustments, heuristics)

        promoted = set(adjustments.get("promote") or [])
        deferred = set(adjustments.get("defer") or [])

        updated_plan = self._apply_priority_shifts(normalized, promoted, deferred)
        sorted_plan = sorted(
            updated_plan,
            key=lambda x: (
                -float(x.get("adjusted_priority", x.get("priority", 0.0)) or 0.0),
                str(x.get("tool", "")),
            ),
        )

        decision_notes: List[str] = list(adjustments.get("notes") or [])
        if promoted:
            decision_notes.append("提升并行优先级: " + ", ".join(sorted(promoted)))
        if deferred:
            decision_notes.append("延后处理: " + ", ".join(sorted(deferred)))

        max_parallel = adjustments.get("max_parallel")
        if isinstance(max_parallel, int):
            max_parallel = max(1, min(self._ceiling, max_parallel))
        else:
            max_parallel = heuristics.get("max_parallel")

        return PlanCriticDecision(
            plan=sorted_plan,
            max_parallel=max_parallel,
            notes=decision_notes,
            adjustments={
                "promoted": sorted(promoted),
                "deferred": sorted(deferred),
                "llm_payload": llm_payload,
            },
        )

    async def _llm_recommendation(
        self,
        *,
        query: str,
        plan: Sequence[Dict[str, Any]],
        failed: Sequence[Dict[str, Any]],
        analysis: Dict[str, Any],
        session: Dict[str, Any],
        subgraph_outputs: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        if not self._llm or not hasattr(self._llm, "structured_decision"):
            return None
        try:
            summary_payload = {
                "query": query,
                "pending": [self._plan_item_snapshot(item) for item in plan][:6],
                "failed": [self._plan_item_snapshot(item) for item in failed][:4],
                "recent_outputs": list(subgraph_outputs.keys())[:5],
                "category": analysis.get("category"),
                "features": analysis.get("features"),
            }
        except Exception:
            summary_payload = {
                "query": query,
                "pending": [],
                "failed": [],
                "recent_outputs": list(subgraph_outputs.keys())[:5],
            }

        system_prompt = (
            "You critique execution plans for a LangGraph workflow. "
            "Analyse pending tool invocations and decide whether to adjust concurrency or reorder steps. "
            "Return a JSON object with optional keys: max_parallel (integer), promote (array of tool names), "
            "defer (array of tool names), notes (array of short sentences)."
        )
        user_content = json.dumps(summary_payload, ensure_ascii=False)
        try:
            result = await self._llm.structured_decision(
                system_prompt,
                user_content,
                temperature=self._llm_temperature,
            )
            if isinstance(result, dict):
                return result
        except Exception:
            return None
        return None

    def _plan_item_snapshot(self, item: Dict[str, Any]) -> Dict[str, Any]:
        tool = str(item.get("tool", ""))
        registry_meta = self._commands.get(tool)
        label = registry_meta.label or tool.replace("__", ".")
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        required = bool(metadata.get("required"))
        status = item.get("status", self._plan_manager.STATUS_PENDING)
        return {
            "tool": tool,
            "label": label,
            "status": status,
            "priority": float(item.get("adjusted_priority", item.get("priority", 0.0)) or 0.0),
            "required": required,
        }

    def _parse_llm_payload(self, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            return {}
        promote = self._normalize_string_list(payload.get("promote"))
        defer = self._normalize_string_list(payload.get("defer"))
        notes = self._normalize_string_list(payload.get("notes"))
        max_parallel = payload.get("max_parallel") if isinstance(payload.get("max_parallel"), int) else None
        return {
            "promote": promote,
            "defer": defer,
            "notes": notes,
            "max_parallel": max_parallel,
        }

    @property
    def max_parallel_ceiling(self) -> int:
        return self._ceiling

    @property
    def priority_boost(self) -> float:
        return self._priority_boost

    @property
    def llm_temperature(self) -> float:
        return self._llm_temperature

    def apply_overrides(
        self,
        config: Optional[Dict[str, Any]],
        *,
        defaults: Optional[Dict[str, Any]] = None,
    ) -> None:
        def _coerce_int(value: Any, minimum: int = 1) -> Optional[int]:
            if isinstance(value, int) and value >= minimum:
                return value
            return None

        def _coerce_positive_float(value: Any) -> Optional[float]:
            if isinstance(value, (int, float)) and float(value) > 0:
                return float(value)
            return None

        def _coerce_temperature(value: Any) -> Optional[float]:
            if isinstance(value, (int, float)):
                return max(0.0, min(1.0, float(value)))
            return None

        if isinstance(defaults, dict):
            base_ceiling = _coerce_int(defaults.get("max_parallel_ceiling"), 1)
            base_boost = _coerce_positive_float(defaults.get("priority_boost"))
            base_temp = _coerce_temperature(defaults.get("llm_temperature"))
            self._ceiling = base_ceiling or self._default_ceiling
            self._priority_boost = base_boost or self._default_priority_boost
            self._llm_temperature = base_temp if base_temp is not None else self._default_llm_temperature
        else:
            self._ceiling = self._default_ceiling
            self._priority_boost = self._default_priority_boost
            self._llm_temperature = self._default_llm_temperature

        if not isinstance(config, dict):
            return

        override_ceiling = _coerce_int(config.get("max_parallel_ceiling"), 1)
        if override_ceiling is not None:
            self._ceiling = override_ceiling
        override_boost = _coerce_positive_float(config.get("priority_boost"))
        if override_boost is not None:
            self._priority_boost = override_boost
        if "llm_temperature" in config:
            override_temp = _coerce_temperature(config.get("llm_temperature"))
            if override_temp is not None:
                self._llm_temperature = override_temp

    def _heuristic_adjustments(
        self,
        pending: Sequence[Dict[str, Any]],
        failed: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        promote: Set[str] = set()
        defer: Set[str] = set()
        notes: List[str] = []

        if failed:
            failed_tools = {item.get("tool") for item in failed if item.get("tool")}
            if failed_tools:
                notes.append("检测到失败任务需要复查：" + ", ".join(sorted(failed_tools)))
                promote.update(str(tool) for tool in failed_tools)

        if len(pending) >= 3:
            unique_tools = {item.get("tool") for item in pending if item.get("tool")}
            parallel_hint = min(self._ceiling, max(3, len(unique_tools)))
            return {
                "promote": sorted(promote),
                "defer": sorted(defer),
                "notes": notes,
                "max_parallel": parallel_hint,
            }

        return {
            "promote": sorted(promote),
            "defer": sorted(defer),
            "notes": notes,
        }

    def _merge_adjustments(self, primary: Dict[str, Any], fallback: Dict[str, Any]) -> Dict[str, Any]:
        merged: Dict[str, Any] = {}
        for key in ("promote", "defer", "notes"):
            entries: List[str] = []
            for source in (primary, fallback):
                values = source.get(key)
                if isinstance(values, Iterable) and not isinstance(values, (str, bytes)):
                    entries.extend(str(item) for item in values if item)
            if entries:
                merged[key] = sorted(set(entries))
        max_parallel_primary = primary.get("max_parallel") if isinstance(primary.get("max_parallel"), int) else None
        max_parallel_fallback = fallback.get("max_parallel") if isinstance(fallback.get("max_parallel"), int) else None
        merged["max_parallel"] = max_parallel_primary or max_parallel_fallback
        return merged

    def _apply_priority_shifts(
        self,
        plan: Sequence[Dict[str, Any]],
        promoted: Set[str],
        deferred: Set[str],
    ) -> List[Dict[str, Any]]:
        updated: List[Dict[str, Any]] = []
        for item in plan:
            if not isinstance(item, dict):
                continue
            tool = str(item.get("tool", ""))
            raw_metadata = item.get("metadata")
            if isinstance(raw_metadata, dict):
                metadata = raw_metadata
            else:
                metadata = {}
                item["metadata"] = metadata
            critic_meta = metadata.setdefault("critic", {})
            base_priority = critic_meta.setdefault(
                "baseline_priority",
                float(item.get("adjusted_priority", item.get("priority", 0.0)) or 0.0),
            )
            shift = 0.0
            if tool in promoted:
                shift += self._priority_boost
                critic_meta["last_action"] = "promoted"
            elif tool in deferred:
                if not metadata.get("required"):
                    shift -= self._priority_boost
                    critic_meta["last_action"] = "deferred"
                else:
                    critic_meta["last_action"] = "required_guard"
            else:
                critic_meta.pop("last_action", None)

            new_priority = round(base_priority + shift, 4)
            item["adjusted_priority"] = new_priority
            updated.append(item)
        return updated

    def _normalize_string_list(self, value: Any) -> List[str]:
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []


__all__ = ["PlanCritic", "PlanCriticDecision"]
