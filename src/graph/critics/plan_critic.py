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
    context: Dict[str, Any] = field(default_factory=dict)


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
        self._default_system_prompt = (
            "You critique execution plans for a LangGraph workflow. "
            "Analyse pending and failed tool invocations, consider dynamic context fields such as 'city_context' "
            "(canonical locations with alias coverage) and 'parallel_state' (concurrency limits and task counts), "
            "then decide whether to adjust concurrency or reorder steps. "
            "Return a JSON object with optional keys: max_parallel (integer), promote (array of tool names), "
            "defer (array of tool names), notes (array of short sentences)."
        )
        self._system_prompt = self._default_system_prompt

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

        payload_bundle = self._build_summary_payload(
            query=query,
            plan=pending,
            failed=failed,
            analysis=analysis or {},
            session=session or {},
            subgraph_outputs=subgraph_outputs or {},
        )
        summary_payload = payload_bundle["summary"]
        context_snapshot = payload_bundle.get("context", {})

        llm_payload = await self._llm_recommendation(summary_payload)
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
        decision_notes.extend(self._context_notes(context_snapshot))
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
                "context": context_snapshot or None,
            },
            context=context_snapshot,
        )

    async def _llm_recommendation(
        self,
        summary_payload: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        if not self._llm or not hasattr(self._llm, "structured_decision"):
            return None
        system_prompt = self._system_prompt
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

    def _build_summary_payload(
        self,
        *,
        query: str,
        plan: Sequence[Dict[str, Any]],
        failed: Sequence[Dict[str, Any]],
        analysis: Dict[str, Any],
        session: Dict[str, Any],
        subgraph_outputs: Dict[str, Any],
    ) -> Dict[str, Any]:
        summary_payload: Dict[str, Any] = {
            "query": query,
            "pending": [self._plan_item_snapshot(item) for item in plan][:6],
            "failed": [self._plan_item_snapshot(item) for item in failed][:4],
            "recent_outputs": list(subgraph_outputs.keys())[:5],
            "category": analysis.get("category"),
            "features": analysis.get("features"),
        }

        context: Dict[str, Any] = {}
        city_context = self._collect_city_context(session)
        if city_context:
            context["city_context"] = city_context
            summary_payload["city_context"] = city_context
        parallel_state = self._collect_parallel_state(session, len(plan), len(failed))
        if parallel_state:
            context["parallel_state"] = parallel_state
            summary_payload["parallel_state"] = parallel_state

        if context:
            summary_payload["context"] = context

        return {"summary": summary_payload, "context": context}

    def _collect_city_context(self, session: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        if not isinstance(session, dict):
            return None
        aliases = session.get("city_aliases")
        if not isinstance(aliases, dict) or not aliases:
            return None
        canonical_map: Dict[str, Set[str]] = {}
        for alias, canonical in aliases.items():
            canonical_text = str(canonical).strip() if canonical is not None else ""
            alias_text = str(alias).strip() if alias is not None else ""
            if not canonical_text or not alias_text:
                continue
            canonical_map.setdefault(canonical_text, set()).add(alias_text)
        if not canonical_map:
            return None
        summary: List[Dict[str, Any]] = []
        for canonical, alias_set in sorted(canonical_map.items(), key=lambda item: item[0]):
            alias_list = sorted(alias_set)
            summary.append(
                {
                    "canonical": canonical,
                    "alias_count": len(alias_list),
                    "aliases": alias_list[:4],
                }
            )
        return summary[:6]

    def _collect_parallel_state(
        self,
        session: Dict[str, Any],
        pending_count: int,
        failed_count: int,
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(session, dict):
            session = {}
        state: Dict[str, Any] = {}
        current_limit = session.get("plan_critic_parallel_limit")
        if isinstance(current_limit, (int, float)):
            state["current_limit"] = int(current_limit)
        baseline_limit = session.get("plan_parallel_baseline")
        if isinstance(baseline_limit, (int, float)):
            state["baseline_limit"] = int(baseline_limit)
        if isinstance(pending_count, int):
            state["pending_tasks"] = max(pending_count, 0)
        if isinstance(failed_count, int) and failed_count > 0:
            state["failed_tasks"] = failed_count
        return state or None

    def _context_notes(self, context: Dict[str, Any]) -> List[str]:
        notes: List[str] = []
        city_context = context.get("city_context") if isinstance(context, dict) else None
        if isinstance(city_context, list) and city_context:
            samples: List[str] = []
            for entry in city_context[:3]:
                canonical = str(entry.get("canonical", "")).strip()
                if not canonical:
                    continue
                alias_count = entry.get("alias_count")
                label = canonical
                if isinstance(alias_count, int) and alias_count >= 0:
                    label = f"{label}({alias_count})"
                samples.append(label)
            if samples:
                notes.append("城市归一化覆盖: " + "，".join(samples))
        parallel_state = context.get("parallel_state") if isinstance(context, dict) else None
        if isinstance(parallel_state, dict) and parallel_state:
            segments: List[str] = []
            current = parallel_state.get("current_limit")
            if isinstance(current, int):
                segments.append(f"当前并发{current}")
            baseline = parallel_state.get("baseline_limit")
            if isinstance(baseline, int):
                segments.append(f"基线{baseline}")
            pending = parallel_state.get("pending_tasks")
            if isinstance(pending, int):
                segments.append(f"待处理{pending}")
            failed = parallel_state.get("failed_tasks")
            if isinstance(failed, int):
                segments.append(f"失败复查{failed}")
            if segments:
                notes.append("并发上下文: " + "，".join(segments))
        return notes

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
            base_prompt = defaults.get("system_prompt")
            if isinstance(base_prompt, str) and base_prompt.strip():
                self._system_prompt = base_prompt.strip()
            else:
                self._system_prompt = self._default_system_prompt
        else:
            self._ceiling = self._default_ceiling
            self._priority_boost = self._default_priority_boost
            self._llm_temperature = self._default_llm_temperature
            self._system_prompt = self._default_system_prompt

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
        prompt_override = config.get("system_prompt")
        if isinstance(prompt_override, str) and prompt_override.strip():
            self._system_prompt = prompt_override.strip()

    @property
    def system_prompt(self) -> str:
        return self._system_prompt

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
