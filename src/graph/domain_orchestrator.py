from __future__ import annotations

import asyncio
import importlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.plan_manager import PlanManager
from src.tool_runtime_coordinator import ToolRuntimeCoordinator
from src.multi_mcp_manager import MultiMCPManager
from src.graph.task_types import DomainTaskResult, TaskBuildContext, TaskBuilder
from src.graph.subgraphs import TaskSubgraphRunner, TaskSubgraphOutput
from src.configuration.config_loader import ConfigLoader
from src.concurrency_manager import ConcurrencyManager


@dataclass
class TaskDefinition:
    name: str
    builder: TaskBuilder
    config: Dict[str, Any]
    cfg_key: str
    enabled: bool = True
    runner: Optional[TaskSubgraphRunner] = None


class ParallelDomainOrchestrator:
    """并行执行跨领域子任务的调度器。"""

    STATUS_SUCCEEDED = "succeeded"
    STATUS_FAILED = "failed"
    STATUS_SKIPPED = "skipped"

    _CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "domains.json"

    def __init__(
        self,
        mcp_manager: MultiMCPManager,
        tool_runtime: ToolRuntimeCoordinator,
        plan_manager: PlanManager,
        *,
        config_loader: Optional[ConfigLoader] = None,
        concurrency: Optional[ConcurrencyManager] = None,
    ) -> None:
        self._mcp_manager = mcp_manager
        self._tool_runtime = tool_runtime
        self._plan_manager = plan_manager
        self._config_loader = config_loader
        self._concurrency = concurrency
        self._task_definitions = self._load_task_definitions()
        self._initialize_subgraphs()

    async def run(
        self,
        analysis: Dict[str, Any],
        plan: List[Dict[str, Any]],
        session_ctx: Dict[str, Any],
        cfg: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, Any], List[str], List[Dict[str, Any]]]:
        """执行符合条件的领域任务，返回更新后的 plan、session、输出及计划增量。"""

        updated_plan = list(plan or [])
        merged_session = dict(session_ctx or {})
        outputs: Dict[str, Any] = {}
        logs: List[str] = []
        plan_contributions: List[Dict[str, Any]] = []
        scheduler_cfg = self._scheduler_config()
        candidate_specs: List[Tuple[float, TaskDefinition, Dict[str, Any], List[str]]] = []
        deferred_specs: List[Tuple[TaskDefinition, str]] = []
        for spec in self._task_definitions:
            if not spec.enabled:
                continue
            runtime_entry = (cfg or {}).get(spec.cfg_key, {}) if isinstance(cfg, dict) else {}
            if isinstance(runtime_entry, dict) and runtime_entry.get("enabled", True) is False:
                continue
            runtime_config = runtime_entry if isinstance(runtime_entry, dict) else {}
            runner = spec.runner
            if runner is None:
                continue
            should_run, reason = self._should_run_subgraph(spec, updated_plan, analysis, merged_session)
            if not should_run:
                if reason:
                    logs.append(f"  -> 子图[{spec.name}] 条件未满足：{reason}")
                continue
            priority, priority_meta = self._compute_dynamic_priority(
                spec,
                analysis,
                merged_session,
                runtime_config,
                scheduler_cfg,
            )
            candidate_specs.append((priority, spec, runtime_config, priority_meta))

        if not candidate_specs:
            return updated_plan, merged_session, outputs, logs, plan_contributions

        candidate_specs.sort(key=lambda item: item[0], reverse=True)

        max_parallel = self._resolve_parallel_limit(
            scheduler_cfg,
            merged_session,
            cfg,
            len(candidate_specs),
        )

        selected = candidate_specs[:max_parallel]
        skipped = candidate_specs[max_parallel:]

        subgraph_tasks: List[asyncio.Task[TaskSubgraphOutput]] = []
        for priority, spec, runtime_config, priority_meta in selected:
            if priority_meta:
                logs.append(
                    f"  -> 子图[{spec.name}] 优先级 {priority:.1f}（" + "；".join(priority_meta) + "）"
                )
            context = TaskBuildContext(
                name=spec.name,
                analysis=analysis,
                session_ctx=merged_session,
                plan_snapshot=list(updated_plan),
                static_config=spec.config,
                runtime_config=runtime_config,
                mcp_manager=self._mcp_manager,
                tool_runtime=self._tool_runtime,
                plan_manager=self._plan_manager,
            )
            subgraph_tasks.append(asyncio.create_task(self._run_subgraph_with_limit(spec, context)))

        for _, spec, _, _ in skipped:
            logs.append(
                f"  -> 子图[{spec.name}] 暂缓执行：超出并行上限（{max_parallel}）"
            )

        results = await asyncio.gather(*subgraph_tasks, return_exceptions=True)

        for item in results:
            if isinstance(item, Exception):
                logs.append(f"  -> 子图执行异常: {item!r}")
                continue
            if not isinstance(item, TaskSubgraphOutput):
                continue

            logs.extend(item.logs)
            if item.result is None:
                continue

            res = item.result
            if res.session_patch:
                merged_session.update(res.session_patch)
            if res.payload:
                outputs[res.name] = res.payload
            if res.tool:
                plan_item = self._integrate_tool_result(updated_plan, res)
                if plan_item:
                    plan_contributions.append(plan_item)

        return updated_plan, merged_session, outputs, logs, plan_contributions

    async def _run_subgraph_with_limit(self, spec: TaskDefinition, context: TaskBuildContext) -> TaskSubgraphOutput:
        try:
            if self._concurrency:
                return await self._concurrency.run(
                    "subgraph",
                    spec.runner.run(context),
                    label=spec.name,
                )
            return await spec.runner.run(context)
        except asyncio.TimeoutError:
            timeout = self._concurrency.timeout_for("subgraph") if self._concurrency else None
            if isinstance(timeout, (int, float)):
                detail = f"{timeout:.1f}s"
            else:
                detail = "未设定"
            logs = [f"  -> 子图[{spec.name}] 超时（{detail}）"]
            return TaskSubgraphOutput(
                name=spec.name,
                result=None,
                logs=logs,
                skipped=True,
                skip_reason="timeout",
            )

    # ------------------------------------------------------------------
    # Configuration helpers
    # ------------------------------------------------------------------
    def _get_task_spec(self, name: str) -> Optional[TaskDefinition]:
        for spec in self._task_definitions:
            if spec.name == name:
                return spec
        return None

    def _build_task_with_runtime(
        self,
        spec: Optional[TaskDefinition],
        analysis: Dict[str, Any],
        session_ctx: Dict[str, Any],
        runtime_cfg: Optional[Dict[str, Any]] = None,
        plan_snapshot: Optional[List[Dict[str, Any]]] = None,
    ):
        if spec is None or not spec.enabled:
            return None
        runtime_config = runtime_cfg if isinstance(runtime_cfg, dict) else {}
        context = TaskBuildContext(
            name=spec.name,
            analysis=analysis,
            session_ctx=session_ctx,
            plan_snapshot=list(plan_snapshot or []),
            static_config=spec.config,
            runtime_config=runtime_config,
            mcp_manager=self._mcp_manager,
            tool_runtime=self._tool_runtime,
            plan_manager=self._plan_manager,
        )
        return spec.builder(context)

    def _build_transit_task(self, analysis: Dict[str, Any], session_ctx: Dict[str, Any]):
        spec = self._get_task_spec("transit")
        return self._build_task_with_runtime(spec, analysis, session_ctx)

    def _build_tickets_task(self, analysis: Dict[str, Any], session_ctx: Dict[str, Any]):
        spec = self._get_task_spec("tickets")
        return self._build_task_with_runtime(spec, analysis, session_ctx)

    def _load_task_definitions(self) -> List[TaskDefinition]:
        payload = self._safe_load_config()
        entries = payload.get("parallel_tasks") if isinstance(payload, dict) else None
        definitions: List[TaskDefinition] = []
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                builder_path = entry.get("builder")
                if not builder_path:
                    continue
                builder = self._import_builder(str(builder_path))
                if builder is None:
                    continue
                name = str(entry.get("name") or builder_path)
                config = entry.get("config") if isinstance(entry.get("config"), dict) else {}
                cfg_key = str(entry.get("config_key") or name)
                enabled = bool(entry.get("enabled", True))
                definitions.append(TaskDefinition(name=name, builder=builder, config=config, cfg_key=cfg_key, enabled=enabled))
        if not definitions:
            definitions = self._default_task_definitions()
        return definitions

    def _initialize_subgraphs(self) -> None:
        for spec in self._task_definitions:
            if spec.runner is None:
                spec.runner = TaskSubgraphRunner(spec.name, spec.builder)

    def _should_run_subgraph(
        self,
        spec: TaskDefinition,
        plan: List[Dict[str, Any]],
        analysis: Dict[str, Any],
        session_ctx: Dict[str, Any],
    ) -> tuple[bool, Optional[str]]:
        pending_tools: set[str] = set()
        for item in plan or []:
            if not isinstance(item, dict):
                continue
            if item.get("status") == self._plan_manager.STATUS_SUCCEEDED:
                continue
            tool_name = item.get("tool")
            if isinstance(tool_name, str):
                pending_tools.add(tool_name)

        config_tools: List[str] = []
        tool_cfg = spec.config.get("tool")
        if isinstance(tool_cfg, str):
            config_tools.append(tool_cfg)
        extra_tools = spec.config.get("tools")
        if isinstance(extra_tools, list):
            config_tools.extend(str(t) for t in extra_tools if isinstance(t, str))

        for tool_name in config_tools:
            if tool_name in pending_tools:
                ok, reason = self._conditions_satisfied(spec, analysis, session_ctx, plan)
                if not ok:
                    return False, reason
                return True, None

        result_type = spec.config.get("result_type") or spec.config.get("type")
        plan_types_cfg = spec.config.get("plan_types")
        plan_types: set[str] = set()
        if isinstance(plan_types_cfg, list):
            plan_types.update(str(pt) for pt in plan_types_cfg if isinstance(pt, str))
        if isinstance(result_type, str):
            plan_types.add(result_type)
        for item in plan or []:
            if not isinstance(item, dict):
                continue
            if item.get("status") == self._plan_manager.STATUS_SUCCEEDED:
                continue
            metadata = item.get("metadata")
            plan_type = metadata.get("type") if isinstance(metadata, dict) else None
            if plan_types and plan_type in plan_types:
                ok, reason = self._conditions_satisfied(spec, analysis, session_ctx, plan)
                if not ok:
                    return False, reason
                return True, None

        result_type = None  # avoid stale value usage if not matched

        if spec.config.get("always_on") is True:
            ok, reason = self._conditions_satisfied(spec, analysis, session_ctx, plan)
            if not ok:
                return False, reason
            return True, None

        ok, reason = self._conditions_satisfied(spec, analysis, session_ctx, plan)
        if not ok:
            return False, reason

        return False, None

    def _conditions_satisfied(
        self,
        spec: TaskDefinition,
        analysis: Dict[str, Any],
        session_ctx: Dict[str, Any],
        plan: List[Dict[str, Any]],
    ) -> tuple[bool, Optional[str]]:
        conditions = spec.config.get("conditions")
        if not isinstance(conditions, list) or not conditions:
            return True, None

        for entry in conditions:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            params = entry.get("params") if isinstance(entry.get("params"), dict) else {}
            handler = getattr(self, f"_condition_{name}", None)
            if not callable(handler):
                return False, f"未知条件 {name}"
            if not handler(analysis, session_ctx, plan, params):
                reason = params.get("reason") if isinstance(params, dict) else None
                if not isinstance(reason, str):
                    reason = self._condition_reason(name, params)
                return False, reason
        return True, None

    def _condition_reason(self, name: str, params: Dict[str, Any]) -> str:
        if name == "requires_geo_slots":
            slots = params.get("slots") if isinstance(params.get("slots"), list) else []
            if slots:
                joined = ", ".join(str(s) for s in slots)
                return f"缺少地理槽位：{joined}"
            return "缺少必要的地理槽位"
        return "条件未满足"

    def _condition_requires_geo_slots(
        self,
        analysis: Dict[str, Any],
        session_ctx: Dict[str, Any],
        plan: List[Dict[str, Any]],
        params: Dict[str, Any],
    ) -> bool:
        slots = params.get("slots") if isinstance(params.get("slots"), list) else []
        if not slots:
            return True
        if not isinstance(session_ctx, dict):
            return False
        geo_cache = session_ctx.get("geo_cache")
        if not isinstance(geo_cache, dict):
            return False
        for slot in slots:
            entry = geo_cache.get(slot)
            if not isinstance(entry, dict):
                return False
            location = entry.get("location")
            if not location or not isinstance(location, str):
                return False
        return True

    def _scheduler_config(self) -> Dict[str, Any]:
        if not self._config_loader:
            return {}
        try:
            payload = self._config_loader.get("langgraph_overrides") or {}
        except Exception:
            return {}
        scheduler_cfg = payload.get("scheduler")
        return scheduler_cfg if isinstance(scheduler_cfg, dict) else {}

    def _resolve_parallel_limit(
        self,
        scheduler_cfg: Dict[str, Any],
        session_ctx: Dict[str, Any],
        runtime_cfg: Dict[str, Any],
        candidate_count: int,
    ) -> int:
        limit: Optional[int] = None
        scheduler_limit = scheduler_cfg.get("max_parallel")
        if isinstance(scheduler_limit, int) and scheduler_limit > 0:
            limit = scheduler_limit
        runtime_scheduler = runtime_cfg.get("scheduler") if isinstance(runtime_cfg, dict) else None
        if isinstance(runtime_scheduler, dict):
            runtime_limit = runtime_scheduler.get("max_parallel")
            if isinstance(runtime_limit, int) and runtime_limit > 0:
                limit = runtime_limit
        if isinstance(session_ctx, dict):
            critic_limit = session_ctx.get("plan_critic_parallel_limit")
            if isinstance(critic_limit, int) and critic_limit > 0:
                limit = critic_limit if limit is None else min(limit, critic_limit)
            notes = session_ctx.get("plan_critic_notes")
            if isinstance(notes, list):
                for note in notes:
                    if not isinstance(note, str):
                        continue
                    match = re.search(r"并行上限调整为\s*(\d+)", note)
                    if match:
                        note_limit = int(match.group(1))
                        if note_limit > 0:
                            limit = note_limit if limit is None else min(limit, note_limit)
                        break
        if limit is None or limit <= 0:
            limit = candidate_count
        if self._concurrency:
            concurrency_limit = self._concurrency.limit_for("subgraph")
            if isinstance(concurrency_limit, int) and concurrency_limit > 0:
                limit = min(limit, concurrency_limit)
        return max(1, min(limit, candidate_count))

    def _compute_dynamic_priority(
        self,
        spec: TaskDefinition,
        analysis: Dict[str, Any],
        session_ctx: Dict[str, Any],
        runtime_config: Dict[str, Any],
        scheduler_cfg: Dict[str, Any],
    ) -> Tuple[float, List[str]]:
        base_priorities = (
            scheduler_cfg.get("base_priority") if isinstance(scheduler_cfg.get("base_priority"), dict) else {}
        )
        base_value = base_priorities.get(spec.name)
        if base_value is None and isinstance(runtime_config, dict):
            base_value = runtime_config.get("priority")
        if base_value is None:
            base_value = spec.config.get("priority")
        base = float(base_value) if isinstance(base_value, (int, float)) else 100.0
        baseline = base
        details: List[str] = [f"基础 {baseline:.1f}"]

        plan_cfg = (
            scheduler_cfg.get("plan_critic") if isinstance(scheduler_cfg.get("plan_critic"), dict) else {}
        )
        boost = float(plan_cfg.get("boost", 12.0)) if isinstance(plan_cfg.get("boost"), (int, float)) else 12.0
        penalty = float(plan_cfg.get("penalty", 15.0)) if isinstance(plan_cfg.get("penalty"), (int, float)) else 15.0

        if isinstance(session_ctx, dict):
            notes = session_ctx.get("plan_critic_notes")
            if isinstance(notes, list):
                for note in notes:
                    if not isinstance(note, str):
                        continue
                    lowered = note.lower()
                    if not self._note_mentions_spec(lowered, spec):
                        continue
                    if any(keyword in lowered for keyword in ("提升", "优先", "提速", "increase priority")):
                        base += boost
                        details.append(f"PlanCritic +{boost:.1f}")
                        break
                    if any(keyword in lowered for keyword in ("延后", "延迟", "降低", "defer", "跳过")):
                        base -= penalty
                        details.append(f"PlanCritic -{penalty:.1f}")
                        break

        failure_cfg = (
            scheduler_cfg.get("failure_penalty") if isinstance(scheduler_cfg.get("failure_penalty"), dict) else {}
        )
        threshold = float(failure_cfg.get("threshold", 0.5)) if isinstance(failure_cfg.get("threshold"), (int, float)) else 0.5
        window = int(failure_cfg.get("window", 10)) if isinstance(failure_cfg.get("window"), int) else 10
        penalty_factor = float(failure_cfg.get("penalty", 18.0)) if isinstance(failure_cfg.get("penalty"), (int, float)) else 18.0
        minimum_failures = (
            int(failure_cfg.get("minimum_failures", 2)) if isinstance(failure_cfg.get("minimum_failures"), int) else 2
        )

        tools = spec.config.get("tools") if isinstance(spec.config.get("tools"), list) else []
        for tool_name in tools:
            stats = self._tool_runtime.tool_failure_stats(str(tool_name), window=window)
            try:
                failures = int(stats.get("failures") or 0)
                ratio = float(stats.get("failure_ratio") or 0.0)
            except (TypeError, ValueError):
                failures = 0
                ratio = 0.0
            if failures >= minimum_failures and ratio >= threshold:
                deduction = penalty_factor * ratio
                base -= deduction
                details.append(f"{tool_name} 失败率 {ratio:.2f} → -{deduction:.1f}")

        return base, details

    def _note_mentions_spec(self, note: str, spec: TaskDefinition) -> bool:
        needles = {spec.name.lower()}
        label = spec.config.get("log_label")
        if isinstance(label, str):
            needles.add(label.lower())
        tools = spec.config.get("tools") if isinstance(spec.config.get("tools"), list) else []
        for tool in tools:
            needles.add(str(tool).lower())
        return any(keyword and keyword in note for keyword in needles)

    def _safe_load_config(self) -> Dict[str, Any]:
        if not self._CONFIG_PATH.exists():
            return {}
        try:
            return json.loads(self._CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _import_builder(self, dotted_path: str) -> Optional[TaskBuilder]:
        try:
            module_path, attr = dotted_path.rsplit(".", 1)
        except ValueError:
            return None
        try:
            module = importlib.import_module(module_path)
        except Exception:
            return None
        candidate = getattr(module, attr, None)
        if callable(candidate):
            return candidate
        return None

    def _default_task_definitions(self) -> List[TaskDefinition]:
        fallback_paths = [
            {
                "name": "transit",
                "builder": "src.graph.task_factories.build_transit_task",
                "cfg_key": "transit",
                "config": {
                    "feature_keywords": ["公交", "地铁", "公共交通"],
                    "category_hints": ["route", "travel_itinerary", "transit"],
                    "tool": "amap__maps_direction_transit_integrated",
                },
            },
            {
                "name": "tickets",
                "builder": "src.graph.task_factories.build_tickets_task",
                "cfg_key": "tickets",
                "config": {},
            },
        ]
        definitions: List[TaskDefinition] = []
        for item in fallback_paths:
            builder = self._import_builder(item["builder"])
            if not builder:
                continue
            definitions.append(
                TaskDefinition(
                    name=item["name"],
                    builder=builder,
                    config=item.get("config", {}),
                    cfg_key=item.get("cfg_key", item["name"]),
                    enabled=True,
                )
            )
        return definitions

    # ------------------------------------------------------------------
    def _integrate_tool_result(self, plan: List[Dict[str, Any]], result: DomainTaskResult) -> Optional[Dict[str, Any]]:
        if result.status == self.STATUS_SKIPPED:
            return None
        tool_name = result.tool
        if not tool_name:
            return None
        plan_item = None
        for item in plan:
            if not isinstance(item, dict):
                continue
            if item.get("tool") != tool_name:
                continue
            if self._args_subset(item.get("args", {}), result.args):
                plan_item = item
                break
        if plan_item is None:
            plan_item = {
                "tool": tool_name,
                "args": dict(result.args),
                "priority": result.metadata.get("priority", 0.0),
                "status": PlanManager.STATUS_PENDING,
                "metadata": dict(result.metadata),
            }
            plan.append(plan_item)

        payload = result.payload if isinstance(result.payload, dict) else {}
        success = payload.get("success")
        if result.status == self.STATUS_SUCCEEDED or success is True:
            plan_item["status"] = PlanManager.STATUS_SUCCEEDED
            plan_item.pop("last_error", None)
            plan_item.pop("last_error_type", None)
            plan_item["last_result_excerpt"] = self._plan_summary(payload)
        elif result.status == self.STATUS_FAILED or success is False:
            plan_item["status"] = PlanManager.STATUS_FAILED
            plan_item["last_error"] = payload.get("error") or payload.get("message")
            plan_item["last_error_type"] = payload.get("error_type")
            plan_item["last_result_excerpt"] = self._plan_summary(payload)
        else:
            plan_item.setdefault("last_result_excerpt", self._plan_summary(payload))

        return dict(plan_item)

    def _plan_summary(self, payload: Dict[str, Any]) -> str:
        return self._plan_manager._summarize(payload.get("result") if isinstance(payload, dict) else None)

    def _args_subset(self, expected: Dict[str, Any], actual: Dict[str, Any]) -> bool:
        if not isinstance(expected, dict) or not isinstance(actual, dict):
            return False
        for key, value in expected.items():
            if key not in actual:
                return False
            other = actual[key]
            if isinstance(value, dict):
                if not self._args_subset(value, other):
                    return False
            else:
                if other != value:
                    return False
        return True
