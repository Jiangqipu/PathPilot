import sys
import os
import json
import asyncio
import traceback
import re
import time
import uuid
from pathlib import Path
from collections import Counter
from dataclasses import asdict
from typing import List, Dict, Any, TypedDict, Annotated, Optional, Tuple, Set

from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, BaseMessage, SystemMessage
from langchain_core.messages.tool import ToolCall
from langchain_core.runnables import RunnableConfig

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager
from src.slot_filler import SlotFiller, SlotAnalysis
from src.strategy_store import StrategyStore
from src.telemetry import TelemetryRecorder
from src.batch_processing_enhancer import BatchProcessingEnhancer
from src.model_policy import ModelPolicy
from src.plugins.plugin_manager import PluginManager
from src.plan_manager import PlanManager
from src.tool_argument_binder import ToolArgumentBinder
from src.tool_runtime_coordinator import ToolRuntimeCoordinator
from src.domain_planner import DomainPlanner
from src.domain_template_registry import get_domain_template_registry
from src.tool_strategy_registry import get_tool_strategy_registry
from src.context_resolver import ContextResolver
from src.graph.domain_orchestrator import ParallelDomainOrchestrator
from src.graph.critics import PlanCritic
from src.progress_reporter import ProgressReporter
from src.configuration import get_config_loader
from src.commands import CommandRegistry
from src.persistence import CheckpointManager
from src.state_models import SessionContext
from src.concurrency_manager import ConcurrencyManager

PLAN_STATUS_PENDING = PlanManager.STATUS_PENDING
PLAN_STATUS_COMPLETED = PlanManager.STATUS_SUCCEEDED
PLAN_STATUS_FAILED = PlanManager.STATUS_FAILED

LANGGRAPH_OVERRIDES_PATH = Path(__file__).resolve().parents[1] / "config" / "langgraph_overrides.json"
UI_METADATA_PATH = Path(__file__).resolve().parents[1] / "config" / "ui_metadata.json"

DEFAULT_UI_METADATA: Dict[str, Any] = {
    "tool_action_names": {
        "12306__get-current-date": "查询当前日期",
        "12306__get-station-code-of-citys": "查询城市火车站代码",
        "12306__get-stations-code-in-city": "查询城市所有火车站",
        "12306__get-station-code-by-names": "查询具体火车站代码",
        "12306__get-tickets": "查询火车票",
        "amap__maps_weather": "查询天气",
        "amap__maps_geo": "解析地理位置",
        "amap__maps_text_search": "搜索地点信息",
        "amap__maps_around_search": "搜索周边地点",
        "amap__maps_search_detail": "获取地点详情",
        "amap__maps_direction_driving": "规划驾车路线",
        "amap__maps_direction_transit_integrated": "规划公共交通路线",
    },
    "stage_groups": {
        "query_received": {"icon": "🧭", "label": "理解需求"},
        "intent_analysis": {"icon": "🧭", "label": "理解需求"},
        "plan_ready": {"icon": "🛠️", "label": "构建计划"},
        "plan_critique": {"icon": "🛠️", "label": "构建计划"},
        "tool_execution": {"icon": "⚡", "label": "执行验证"},
        "validation": {"icon": "⚡", "label": "执行验证"},
        "finalizing": {"icon": "🧾", "label": "整理输出"},
        "completed": {"icon": "🧾", "label": "整理输出"},
    },
    "plan_progress_labels": {
        "geo": "地理定位",
        "hotel_search": "地点详情",
        "station_code": "站点编码",
        "route": "路线规划",
        "transit": "公共交通",
        "tickets": "车票信息",
        "weather": "天气信息",
    },
}

# 状态定义增加一个字段用于传递停滞原因
class AgentState(TypedDict, total=False):
    messages: Annotated[list, add_messages]
    last_tool_signature: Optional[str]
    consecutive_failures: int
    call_history: List[str]
    stagnation_reason: Optional[str]
    telemetry: Dict[str, Any]
    analysis: Optional[Dict[str, Any]]
    plan: List[Dict[str, Any]]
    plan_shared: bool
    plan_delta: List[Dict[str, Any]]
    plan_working: List[Dict[str, Any]]
    pending_tool_hints: List[str]
    validation_feedback: List[Dict[str, Any]]
    last_cycle_had_tools: bool
    session_ctx: Dict[str, Any]
    subgraph_outputs: Dict[str, Any]
    cycle_start_time: Optional[float]
    cycle_count: int
    progress_events: List[Dict[str, Any]]
    checkpoint_token: Optional[str]
    plan_critic_notes: List[str]

class LangGraphApp:
    def __init__(self, llm_manager: UnifiedLLMManager, mcp_manager: MultiMCPManager, max_consecutive_failures: int = 2, repetition_window: int = 4):
        self.llm_manager = llm_manager
        self.mcp_manager = mcp_manager
        self.max_consecutive_failures = max_consecutive_failures
        self.repetition_window = repetition_window
        self.telemetry_recorder = TelemetryRecorder()
        self.concurrency = ConcurrencyManager(self.telemetry_recorder)
        self.tool_runtime = ToolRuntimeCoordinator(
            mcp_manager,
            llm_manager=llm_manager,
            telemetry_recorder=self.telemetry_recorder,
        )
        self.slot_filler = SlotFiller()
        self.strategy_store = StrategyStore()
        self.plan_manager = PlanManager()
        self.batch_enhancer = BatchProcessingEnhancer()
        self.model_policy = ModelPolicy()
        self.plugin_manager = PluginManager()
        self.domain_planner = DomainPlanner()
        self.context_resolver = ContextResolver()
        self.argument_binder = ToolArgumentBinder()
        # Load plan type config (labels & overrides)
        self.tool_strategy = get_tool_strategy_registry()
        self._strategy_plan_labels = self.tool_strategy.plan_type_labels()
        self.config_loader = get_config_loader()
        self.config_loader.register("ui_metadata", UI_METADATA_PATH, default=DEFAULT_UI_METADATA)
        ui_metadata = self.config_loader.get("ui_metadata")
        self._ui_metadata_signature = self._config_signature(ui_metadata)
        self._apply_ui_metadata(ui_metadata)
        self.config_loader.register("langgraph_overrides", LANGGRAPH_OVERRIDES_PATH, default={})
        self.domain_runner = ParallelDomainOrchestrator(
            self.mcp_manager,
            self.tool_runtime,
            self.plan_manager,
            config_loader=self.config_loader,
            concurrency=self.concurrency,
        )
        template_registry = get_domain_template_registry()
        template_overrides = template_registry.tool_type_mapping()
        strategy_overrides = self.tool_strategy.plan_type_overrides()
        merged_overrides = dict(template_overrides)
        merged_overrides.update(strategy_overrides)
        self.plan_type_overrides = merged_overrides
        self.template_registry = template_registry
        self.progress_config = self._load_progress_config()
        self.command_registry = CommandRegistry()
        self.plan_critic = PlanCritic(self.llm_manager, self.plan_manager, self.command_registry)
        self.progress_reporter = ProgressReporter(self.progress_config)
        self._apply_progress_overrides()
        self.plan_match_threshold = 0.6
        # 默认并发上限（可通过配置覆盖）
        self.max_parallel_tools: Optional[int] = 8
        self.graph_recursion_limit = 80
        self.plan_critic_enabled = True
        self._baseline_plan_critic_enabled = True
        self._baseline_plan_critic_config = {
            "max_parallel_ceiling": self.plan_critic.max_parallel_ceiling,
            "priority_boost": self.plan_critic.priority_boost,
            "llm_temperature": self.plan_critic.llm_temperature,
            "system_prompt": self.plan_critic.system_prompt,
        }
        self._baseline_concurrency_config = self.concurrency.export_config()
        self._current_concurrency_config = dict(self._baseline_concurrency_config)

        self.checkpoint_manager = CheckpointManager()
        self.current_thread_id: str = self._new_thread_id()
        self.checkpoint_namespace: Optional[str] = (
            self.checkpoint_manager.namespace if self.checkpoint_manager.enabled else None
        )
        self.last_checkpoint_token: Optional[str] = None

        self.plugins_initialized = False
        self.session_context_model = SessionContext()
        self.session_context: Dict[str, Dict[str, Any]] = self.session_context_model.unwrap()
        self.graph = None
        self.conversation_history: List[BaseMessage] = []
        self.last_query: str = ""
        self.last_run_telemetry: Dict[str, Any] = {}
        self.runtime_tool_cache: Dict[str, Any] = {}
        self._last_plan_overview_signature: Optional[str] = None
        self._last_plan_overview_stage: Optional[str] = None
        self._last_hint_signature: Optional[str] = None
        self._last_domain_supp_sig: Optional[str] = None
        # 路由日志：避免重复打印相同的 Human 内容
        self._last_router_human_sig: Optional[str] = None
        # 记录最近输出的宏阶段，避免重复打印
        self._last_progress_macro: Optional[str] = None
        # 记录上一次 Plan Critic 评估的计划签名，避免重复执行
        self._last_plan_critic_signature: Optional[str] = None
        self._last_executor_critic_sig: Optional[str] = None
        # 预取配置（可选，不存在则为空配置）
        # 预取配置（可选，不存在则为空配置）
        try:
            cfg_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'config', 'prefetch.json'))
            if os.path.exists(cfg_path):
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    self.prefetch_cfg = json.load(f) or {}
            else:
                self.prefetch_cfg = {}
        except Exception:
            # 出错时安全回退为禁用态（空配置）
            self.prefetch_cfg = {}

        # 记录覆盖前的基线
        self._baseline_plan_type_overrides = dict(self.plan_type_overrides)
        self._record_baselines()

        # 根据配置覆盖默认执行参数与标签设定
        initial_overrides = self.config_loader.get("langgraph_overrides")
        self._apply_overrides(initial_overrides)
        self._overrides_signature = self._config_signature(initial_overrides)
        self._baseline_max_parallel = self.max_parallel_tools

    def _load_progress_config(self) -> Dict[str, Any]:
        cfg_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'config', 'progress_config.json'))
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    payload = json.load(f) or {}
                if isinstance(payload, dict):
                    return payload
            except Exception:
                pass
        return {}

    def _apply_ui_metadata(self, metadata: Optional[Dict[str, Any]]) -> None:
        normalized = self._normalize_ui_metadata(metadata or {})
        self._ui_stage_groups = dict(normalized["stage_groups"])
        self._ui_tool_action_names = dict(normalized["tool_action_names"])
        self._ui_plan_type_labels = dict(normalized["plan_progress_labels"])
        self.stage_groups = dict(self._ui_stage_groups)
        self.tool_action_overrides = dict(self._ui_tool_action_names)
        self.plan_type_labels = {**self._ui_plan_type_labels, **self._strategy_plan_labels}

    def _apply_progress_overrides(self) -> None:
        self.stage_groups = dict(self._ui_stage_groups)
        self.tool_action_overrides = dict(self._ui_tool_action_names)
        self.plan_type_labels = {**self._ui_plan_type_labels, **self._strategy_plan_labels}

        stage_overrides = self.progress_config.get('stage_groups') if isinstance(self.progress_config, dict) else None
        if isinstance(stage_overrides, dict):
            for stage_key, override in stage_overrides.items():
                if isinstance(override, dict):
                    icon = str(override.get('icon', ''))
                    label = str(override.get('label', ''))
                    if label:
                        self.stage_groups[str(stage_key)] = (icon, label)
                elif isinstance(override, (list, tuple)) and len(override) >= 2:
                    icon, label = str(override[0]), str(override[1])
                    self.stage_groups[str(stage_key)] = (icon, label)

        tool_overrides = self.progress_config.get('tool_action_names') if isinstance(self.progress_config, dict) else None
        if isinstance(tool_overrides, dict):
            for key, value in tool_overrides.items():
                if isinstance(key, str) and isinstance(value, str):
                    self.tool_action_overrides[key] = value

        plan_labels = self.progress_config.get('plan_progress_labels') if isinstance(self.progress_config, dict) else None
        if isinstance(plan_labels, dict):
            for key, value in plan_labels.items():
                if isinstance(key, str) and isinstance(value, str):
                    self.plan_type_labels[key] = value

    def _record_baselines(self) -> None:
        self._baseline_stage_groups = dict(self.stage_groups)
        self._baseline_plan_type_labels = dict(self.plan_type_labels)
        self._baseline_tool_action_overrides = dict(self.tool_action_overrides)
        self._base_plan_match_threshold = self.plan_match_threshold
        self._baseline_concurrency_config = self.concurrency.export_config()

    def _normalize_ui_metadata(self, payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        stage_groups: Dict[str, tuple[str, str]] = {}
        raw_stage_groups = payload.get('stage_groups') if isinstance(payload.get('stage_groups'), dict) else {}
        for key, value in raw_stage_groups.items():
            icon = label = None
            if isinstance(value, dict):
                icon = value.get('icon')
                label = value.get('label')
            elif isinstance(value, (list, tuple)) and len(value) >= 2:
                icon, label = value[0], value[1]
            if isinstance(key, str) and isinstance(icon, str) and isinstance(label, str):
                stage_groups[key] = (icon, label)

        tool_actions: Dict[str, str] = {}
        raw_tool_names = payload.get('tool_action_names') if isinstance(payload.get('tool_action_names'), dict) else {}
        for key, value in raw_tool_names.items():
            if isinstance(key, str) and isinstance(value, str):
                tool_actions[key] = value

        plan_labels: Dict[str, str] = {}
        raw_plan_labels = payload.get('plan_progress_labels') if isinstance(payload.get('plan_progress_labels'), dict) else {}
        for key, value in raw_plan_labels.items():
            if isinstance(key, str) and isinstance(value, str):
                plan_labels[key] = value

        return {
            'stage_groups': stage_groups,
            'tool_action_names': tool_actions,
            'plan_progress_labels': plan_labels,
        }

    def _refresh_ui_metadata(self) -> None:
        ui_metadata = self.config_loader.get("ui_metadata")
        signature = self._config_signature(ui_metadata)
        if signature == self._ui_metadata_signature:
            return
        self._apply_ui_metadata(ui_metadata)
        self.progress_config = self._load_progress_config()
        self._apply_progress_overrides()
        self._record_baselines()
        overrides = self.config_loader.get("langgraph_overrides")
        self._apply_overrides(overrides)
        self._ui_metadata_signature = signature
        self._overrides_signature = self._config_signature(overrides)
        self._baseline_max_parallel = self.max_parallel_tools

    def _apply_overrides(self, overrides: Optional[Dict[str, Any]]) -> None:
        payload = overrides if isinstance(overrides, dict) else {}

        # Reset to baselines before应用
        self.stage_groups = dict(self._baseline_stage_groups)
        self.plan_type_labels = dict(self._baseline_plan_type_labels)
        self.plan_type_overrides = dict(self._baseline_plan_type_overrides)
        self.tool_action_overrides = dict(self._baseline_tool_action_overrides)
        self.plan_match_threshold = self._base_plan_match_threshold
        self.concurrency.configure_from_dict(self._baseline_concurrency_config)
        concurrency_config = dict(self._baseline_concurrency_config)

        # 重置 Plan Critic 状态至基线
        self.plan_critic_enabled = self._baseline_plan_critic_enabled
        self.plan_critic.apply_overrides(
            None,
            defaults=self._baseline_plan_critic_config,
        )

        # 执行参数
        exec_cfg = payload.get('execution') if isinstance(payload.get('execution'), dict) else None
        if isinstance(exec_cfg, dict):
            plan_threshold = exec_cfg.get('plan_match_threshold')
            if isinstance(plan_threshold, (int, float)):
                self.plan_match_threshold = max(0.0, min(float(plan_threshold), 1.0))

            if 'max_parallel_tools' in exec_cfg:
                max_parallel = exec_cfg.get('max_parallel_tools')
                if isinstance(max_parallel, int):
                    self.max_parallel_tools = max(1, max_parallel)
                    self._baseline_max_parallel = self.max_parallel_tools
                elif max_parallel is None:
                    self.max_parallel_tools = None
                    self._baseline_max_parallel = None
            if 'plan_critic_enabled' in exec_cfg:
                self.plan_critic_enabled = bool(exec_cfg.get('plan_critic_enabled'))

            concurrency_cfg = exec_cfg.get('concurrency') if isinstance(exec_cfg.get('concurrency'), dict) else {}
            default_limit = concurrency_cfg.get('default') or concurrency_cfg.get('global') or exec_cfg.get('global_max_parallel')
            if default_limit is not None:
                concurrency_config['default_limit'] = default_limit
            tool_limit = concurrency_cfg.get('tool')
            if tool_limit is None:
                tool_limit = self.max_parallel_tools
            if tool_limit is not None:
                concurrency_config['tool_limit'] = tool_limit
            subgraph_limit = concurrency_cfg.get('subgraph') or exec_cfg.get('subgraph_max_parallel')
            if subgraph_limit is not None:
                concurrency_config['subgraph_limit'] = subgraph_limit

            timeouts_cfg = exec_cfg.get('timeouts') if isinstance(exec_cfg.get('timeouts'), dict) else {}
            default_timeout = timeouts_cfg.get('default') or exec_cfg.get('default_timeout_seconds')
            if default_timeout is not None:
                concurrency_config['default_timeout'] = default_timeout
            tool_timeout = timeouts_cfg.get('tool') or exec_cfg.get('tool_timeout_seconds')
            if tool_timeout is not None:
                concurrency_config['tool_timeout'] = tool_timeout
            subgraph_timeout = timeouts_cfg.get('subgraph') or exec_cfg.get('subgraph_timeout_seconds')
            if subgraph_timeout is not None:
                concurrency_config['subgraph_timeout'] = subgraph_timeout

        graph_cfg = payload.get('graph') if isinstance(payload.get('graph'), dict) else None
        if isinstance(graph_cfg, dict):
            rec_limit = graph_cfg.get('recursion_limit')
            if isinstance(rec_limit, int) and rec_limit > 0:
                self.graph_recursion_limit = rec_limit

        tool_aliases = payload.get('tool_action_names') if isinstance(payload.get('tool_action_names'), dict) else None
        if isinstance(tool_aliases, dict):
            for key, value in tool_aliases.items():
                if isinstance(key, str) and isinstance(value, str):
                    self.tool_action_overrides[key] = value

        if payload.get('refresh_command_registry') is True:
            self.command_registry.refresh()

        stage_cfg = payload.get('stage_groups') if isinstance(payload.get('stage_groups'), dict) else None
        if isinstance(stage_cfg, dict):
            for key, value in stage_cfg.items():
                icon = label = None
                if isinstance(value, dict):
                    icon = value.get('icon')
                    label = value.get('label')
                elif isinstance(value, (list, tuple)) and len(value) == 2:
                    icon, label = value
                if isinstance(key, str) and isinstance(icon, str) and isinstance(label, str):
                    self.stage_groups[key] = (icon, label)

        plan_labels = payload.get('plan_progress_labels') if isinstance(payload.get('plan_progress_labels'), dict) else None
        if isinstance(plan_labels, dict):
            for key, value in plan_labels.items():
                if isinstance(key, str) and isinstance(value, str):
                    self.plan_type_labels[key] = value

        plan_overrides = payload.get('plan_type_overrides') if isinstance(payload.get('plan_type_overrides'), dict) else None
        if isinstance(plan_overrides, dict):
            for key, value in plan_overrides.items():
                if isinstance(key, str) and isinstance(value, str):
                    self.plan_type_overrides[key] = value

        plan_critic_cfg = payload.get('plan_critic') if isinstance(payload.get('plan_critic'), dict) else None
        self.plan_critic.apply_overrides(
            plan_critic_cfg,
            defaults=self._baseline_plan_critic_config,
        )
        if isinstance(plan_critic_cfg, dict) and "enabled" in plan_critic_cfg:
            self.plan_critic_enabled = bool(plan_critic_cfg["enabled"])
        self._baseline_plan_critic_config = {
            "max_parallel_ceiling": self.plan_critic.max_parallel_ceiling,
            "priority_boost": self.plan_critic.priority_boost,
            "llm_temperature": self.plan_critic.llm_temperature,
            "system_prompt": self.plan_critic.system_prompt,
        }
        self._baseline_plan_critic_enabled = self.plan_critic_enabled

        self.concurrency.configure_from_dict(concurrency_config)
        self._current_concurrency_config = dict(concurrency_config)

        self.domain_planner.apply_overrides(payload.get('domains'))
        self.model_policy.apply_overrides(payload.get('model_policy'))

    def _config_signature(self, payload: Optional[Dict[str, Any]]) -> Optional[str]:
        if not payload:
            return None
        try:
            return json.dumps(payload, ensure_ascii=False, sort_keys=True)
        except TypeError:
            return None

    def _maybe_refresh_overrides(self) -> None:
        self._refresh_ui_metadata()
        overrides = self.config_loader.get("langgraph_overrides")
        signature = self._config_signature(overrides)
        if signature != self._overrides_signature:
            self._apply_overrides(overrides)
            self._overrides_signature = signature

    def _apply_llm_overlay(self, analysis: SlotAnalysis, overlay: Dict[str, Any]) -> SlotAnalysis:
        if not isinstance(overlay, dict):
            return analysis
        category = overlay.get("category")
        if isinstance(category, str) and category:
            analysis.category = category
        slots = overlay.get("slots")
        if isinstance(slots, dict):
            for key, value in slots.items():
                if key and value is not None:
                    analysis.slots[key] = value
        confidence = overlay.get("confidence")
        if isinstance(confidence, (int, float)):
            analysis.slots["llm_confidence"] = float(confidence)
        tasks = overlay.get("tasks")
        if isinstance(tasks, list) and tasks:
            analysis.slots["llm_tasks"] = tasks
        features = overlay.get("features")
        if isinstance(features, list):
            existing = {str(item) for item in analysis.features}
            for feature in features:
                text = str(feature)
                if text and text not in existing:
                    analysis.features.append(text)
                    existing.add(text)
        return analysis
    async def clear_history(self):
        if self.checkpoint_manager.enabled:
            try:
                await self.checkpoint_manager.areset_thread(self.current_thread_id)
            except Exception:
                pass
        self.current_thread_id = self._new_thread_id()
        self.conversation_history = []
        self.last_run_telemetry = {}
        self.runtime_tool_cache = {}
        self.session_context_model.reset()
        self.session_context = self.session_context_model.unwrap()
        self._last_plan_overview_signature = None
        self._last_plan_overview_stage = None
        self._last_router_human_sig = None
        self.progress_reporter.reset("")
        self._last_progress_macro = None
        self.last_checkpoint_token = None
        self.max_parallel_tools = getattr(self, "_baseline_max_parallel", self.max_parallel_tools)
        self.concurrency.set_limit("tool", self.max_parallel_tools)
        if hasattr(self, "_current_concurrency_config"):
            self._current_concurrency_config["tool_limit"] = self.max_parallel_tools
        self._last_plan_critic_signature = None
        self._last_executor_critic_sig = None

    def _format_progress_event_message(self, event: Dict[str, Any]) -> Optional[str]:
        try:
            order = int(event.get("order", 0))
        except (TypeError, ValueError):
            order = 0
        label = event.get("label") or event.get("stage") or "未知阶段"
        status_key = event.get("status") or "in_progress"
        status_map = {
            "received": "已记录",
            "in_progress": "执行中",
            "completed": "已完成",
            "pending": "待处理",
            "failed": "失败",
            "stagnated": "已中止",
            "relaxed": "已完成",
            "exact": "已完成",
        }
        status_text = status_map.get(status_key, status_key)
        summary = (event.get("summary") or "").strip()
        detail = event.get("detail")
        lines: List[str] = []
        if isinstance(detail, dict):
            macro_info = detail.get("macro_stage")
            if isinstance(macro_info, dict):
                icon = macro_info.get("icon") or ""
                macro_label = macro_info.get("label") or ""
                macro_key = f"{icon}|{macro_label}" if macro_label else None
                if macro_label and macro_key != self._last_progress_macro:
                    prefix = f"{icon} " if icon else ""
                    lines.append(f"{prefix}阶段：{macro_label}")
                    self._last_progress_macro = macro_key
        main_text = f"📍 #{order:02d} {label} ｜ 状态：{status_text}"
        if summary:
            main_text += f" ｜ {summary}"
        if isinstance(detail, dict):
            info_segments: List[str] = []
            next_step = detail.get("next_step")
            if isinstance(next_step, str) and next_step.strip():
                info_segments.append(f"下一步：{next_step.strip()}")
            notes = detail.get("notes")
            if isinstance(notes, str) and notes.strip():
                info_segments.append(notes.strip())
            if info_segments:
                main_text += " ｜ " + " ｜ ".join(info_segments)
        lines.append(main_text)
        return "\n".join(lines)

    async def _log_update(self, type: str, data: str, queue: Optional[asyncio.Queue] = None):
        if queue: await queue.put({"type": type, "data": data})
        elif type == 'log': print(data)

    async def _log(self, queue: Optional[asyncio.Queue], message: str) -> None:
        await self._log_update('log', message, queue)

    def reset_progress_log_context(self) -> None:
        self._last_progress_macro = None

    def _new_thread_id(self) -> str:
        return uuid.uuid4().hex

    async def shutdown(self) -> None:
        await self.checkpoint_manager.aclose()

    async def _ensure_graph(self):
        if self.graph is None:
            await self.checkpoint_manager.setup()
            self.graph = self._build_graph()
        return self.graph


    def _build_graph(self):
        workflow = StateGraph(AgentState)
        workflow.add_node("intent_analysis", self.intent_analysis_node)
        workflow.add_node("context_resolver", self.context_resolver_node)
        workflow.add_node("subgraph_orchestrator", self.subgraph_orchestrator_node)
        workflow.add_node("plan_critic", self.plan_critic_node)
        workflow.add_node("plan_consolidator", self.plan_consolidator_node)
        workflow.add_node("model_selection", self.model_selection_node)
        workflow.add_node("router", self.router_node)
        workflow.add_node("executor", self.executor_node)
        workflow.add_node("validator", self.validator_node)
        workflow.add_node("stagnation_check", self.stagnation_check_node)
        workflow.set_entry_point("intent_analysis")
        workflow.add_edge("intent_analysis", "context_resolver")
        workflow.add_edge("context_resolver", "subgraph_orchestrator")
        workflow.add_edge("subgraph_orchestrator", "plan_critic")
        workflow.add_edge("plan_critic", "plan_consolidator")
        workflow.add_edge("plan_consolidator", "model_selection")
        workflow.add_edge("model_selection", "router")
        workflow.add_conditional_edges("router", self.should_continue, {"continue": "executor", "end": END})
        workflow.add_edge("executor", "validator")
        workflow.add_edge("validator", "stagnation_check")
        workflow.add_conditional_edges("stagnation_check", self.check_for_stagnation, {"continue": "subgraph_orchestrator", "stagnate": END})
        checkpointer = self.checkpoint_manager.saver if self.checkpoint_manager.enabled else None
        return workflow.compile(checkpointer=checkpointer)

    
    async def _record_progress_event(
        self,
        state: Optional[AgentState],
        stage: str,
        summary: str,
        status: str = "in_progress",
        detail: Optional[Dict[str, Any]] = None,
        queue: Optional[asyncio.Queue] = None,
    ) -> Dict[str, Any]:
        stage_group = self.stage_groups.get(stage)
        detail_payload: Dict[str, Any] = {}
        if isinstance(detail, dict):
            detail_payload.update(detail)
        if stage_group:
            icon, label = stage_group
            detail_payload.setdefault("macro_stage", {"icon": icon, "label": label})
        safe_detail: Dict[str, Any] = {}
        for key, value in detail_payload.items():
            try:
                json.dumps(value, ensure_ascii=False)
                safe_detail[key] = value
            except TypeError:
                safe_detail[key] = str(value)
        event = self.progress_reporter.record(stage, summary, status=status, detail=safe_detail)
        if queue:
            await self._log_update('progress_event', json.dumps(event, ensure_ascii=False), queue)
        else:
            formatted = self._format_progress_event_message(event)
            if formatted:
                await self._log_update('log', formatted, queue)
        return event

    async def context_resolver_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        analysis = state.get('analysis') or {}
        if not isinstance(analysis, dict):
            return {}
        session_ctx = state.get("session_ctx") or self.session_context
        resolved, _ = self.context_resolver.resolve(analysis, session_ctx)
        # resolver mutates slots in-place; ensure state carries updated analysis
        state['analysis'] = resolved
        return {'analysis': state['analysis']}

    def _get_tool_calls_from_message(self, msg: BaseMessage) -> List[Dict]:
        """Extract and normalize tool_calls from an LLM message.

        - Supports OpenAI function-style tool calls: {id, type:'function', function:{name,arguments}}
        - Always returns dicts with 'id', 'name', and 'args' keys.
        """
        raw = getattr(msg, 'tool_calls', []) or getattr(msg, 'additional_kwargs', {}).get('tool_calls', [])
        if not raw:
            return []
        items: List[Dict[str, Any]] = []
        for tc in raw:
            if hasattr(tc, 'dict'):
                try:
                    tc = tc.dict()
                except Exception:
                    try:
                        tc = dict(tc or {})
                    except Exception:
                        continue
            if not isinstance(tc, dict):
                continue
            if 'function' in tc and isinstance(tc.get('function'), dict):
                fn = tc.get('function') or {}
                name = fn.get('name')
                args = fn.get('arguments')
                if isinstance(args, str):
                    try:
                        import json as _json
                        args = _json.loads(args)
                    except Exception:
                        args = {}
                elif not isinstance(args, dict):
                    args = {}
                items.append({'id': tc.get('id'), 'name': name, 'args': args})
            else:
                name = tc.get('name')
                args = tc.get('args') if isinstance(tc.get('args'), dict) else {}
                items.append({'id': tc.get('id'), 'name': name, 'args': args})
        return items

    def _create_tool_signature(self, tool_name: str, tool_args: Dict) -> str:
        sorted_args_str = json.dumps(tool_args, sort_keys=True); return f"{tool_name}|{sorted_args_str}"

    def _summarize_message_for_log(self, msg: BaseMessage) -> str:
        if isinstance(msg, SystemMessage): return f"  -> 🧠 System: [已加载系统指令]"
        if isinstance(msg, HumanMessage): return f"  -> 👤 Human: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, AIMessage):
            tool_calls = self._get_tool_calls_from_message(msg)
            if tool_calls:
                tool_names = [tc.get('name', 'unknown').replace('__', '.') for tc in tool_calls]
                return f"  -> 🤖 AI -> 🛠️  请求工具: [{', '.join(tool_names)}]"
            else: return f"  -> 🤖 AI: {msg.content[:100]}{'...' if len(msg.content) > 100 else ''}"
        elif isinstance(msg, ToolMessage):
            content_str = str(msg.content)
            return "  -> 🛠️  工具返回 ({}): {}".format(msg.name.replace("__", ".")[:30], content_str)
        return "  -> ❔ 未知消息"

    def _normalize_tool_name(self, tool_name: Optional[str]) -> Optional[str]:
        if not isinstance(tool_name, str):
            return None
        return tool_name if '__' in tool_name else tool_name.replace('.', '__')

    def _normalize_city_value(
        self,
        value: Optional[str],
        session_ctx: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        if not isinstance(value, str):
            return None
        candidate = value.strip()
        if not candidate:
            return None
        normalizer = getattr(self.tool_runtime, "normalize_city_value", None)
        if callable(normalizer):
            try:
                normalized = normalizer(candidate, session_ctx or self.session_context)
                if normalized:
                    return normalized
            except Exception:
                pass
        if candidate.endswith("市") and len(candidate) > 1:
            candidate = candidate[:-1]
        return candidate or None

    def _describe_tool_action(
        self,
        tool_name: Optional[str],
        args: Optional[Dict[str, Any]] = None,
        plan_item: Optional[Dict[str, Any]] = None,
        analysis: Optional[Dict[str, Any]] = None,
    ) -> str:
        normalized = self._normalize_tool_name(tool_name) or ""
        args = args or {}
        slots = analysis.get('slots', {}) if isinstance(analysis, dict) and isinstance(analysis.get('slots'), dict) else {}
        plan_metadata = plan_item.get('metadata') if isinstance(plan_item, dict) else {}
        plan_type = plan_metadata.get('type') if isinstance(plan_metadata, dict) else None
        hotel_target = slots.get('hotel_target') or slots.get('destination_address')
        dest_city_raw = slots.get('destination_city') or slots.get('city')
        dest_city_norm = None
        if isinstance(dest_city_raw, str) and dest_city_raw.strip():
            dest_city_norm = self._normalize_city_value(dest_city_raw, self.session_context)
        dest_city = dest_city_norm or (dest_city_raw.strip() if isinstance(dest_city_raw, str) else dest_city_raw)
        if normalized == "12306__get-current-date":
            return "查询当前日期以锁定目标日期"
        if normalized == "amap__maps_weather":
            city = args.get('city') if isinstance(args, dict) else None
            if isinstance(city, str) and city.strip():
                norm_city = self._normalize_city_value(city, self.session_context) or city.strip()
                return f"获取{norm_city}的天气预报数据"
            return "获取天气预报数据"
        if normalized == "amap__maps_text_search":
            if plan_type == 'hotel_search' and hotel_target:
                feature_desc = ''
                features = analysis.get('features') if isinstance(analysis, dict) else []
                if isinstance(features, list) and features:
                    collected = [f for f in features if isinstance(f, str) and f.strip()]
                    joined = '、'.join(collected)
                    feature_desc = f"（含{joined}）" if joined else ''
                return f"搜索 {hotel_target}{feature_desc} 的酒店候选"
            keyword = args.get('keywords') if isinstance(args, dict) else None
            if isinstance(keyword, str) and keyword.strip():
                return f"搜索 {keyword.strip()} 的地点信息"
            address = args.get('address') if isinstance(args, dict) else None
            if isinstance(address, str) and address.strip():
                return f"搜索 {address.strip()} 的地点信息"
            return "搜索地点信息"
        if normalized == "amap__maps_geo":
            address = args.get('address') if isinstance(args, dict) else None
            if isinstance(address, str) and address.strip():
                return f"解析 {address.strip()} 的地理位置"
            return "解析地理位置信息"
        if normalized == "amap__maps_direction_transit_integrated":
            origin = args.get('origin') if isinstance(args, dict) else None
            destination = args.get('destination') if isinstance(args, dict) else None
            if all(isinstance(val, str) and val.strip() for val in (origin, destination)):
                return f"规划从 {origin.strip()} 到 {destination.strip()} 的公共交通路线"
            return "规划公共交通路线"
        if normalized == "amap__maps_direction_driving":
            origin = args.get('origin') if isinstance(args, dict) else None
            destination = args.get('destination') if isinstance(args, dict) else None
            if all(isinstance(val, str) and val.strip() for val in (origin, destination)):
                return f"规划从 {origin.strip()} 到 {destination.strip()} 的驾车路线"
            return "规划驾车路线"
        if normalized == "amap__maps_around_search":
            keyword = args.get('keywords') if isinstance(args, dict) else None
            if isinstance(keyword, str) and keyword.strip():
                return f"搜索周边的 {keyword.strip()}"
            return "搜索周边地点"
        override_label = self._tool_label(normalized)
        if override_label:
            return override_label
        description = self.command_registry.description(normalized)
        if description:
            return description
        dot_name = normalized.replace('__', '.') if normalized else None
        plan_type = None
        if dot_name:
            plan_type = self.plan_type_overrides.get(dot_name) or self.plan_type_overrides.get(normalized)
        if plan_type:
            label = self.plan_type_labels.get(plan_type, plan_type)
            return f"处理{label}任务"
        return "执行关键任务"

    def _summarize_tool_batch(
        self,
        tool_calls: List[Dict[str, Any]],
        plan_snapshot: List[Dict[str, Any]],
        analysis: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        summaries: List[str] = []
        for call in tool_calls or []:
            if not isinstance(call, dict):
                continue
            name = call.get('name')
            args = call.get('args') if isinstance(call.get('args'), dict) else {}
            plan_item, match_score = self._match_plan_item(name, plan_snapshot, args)
            summaries.append(self._describe_tool_action(name, args, plan_item, analysis))
        return summaries

    def _describe_validation_outcome(self, tool_name: Optional[str], is_valid: bool) -> str:
        normalized = self._normalize_tool_name(tool_name) or ""
        suffix = "通过" if is_valid else "需关注"
        if normalized == "12306__get-current-date":
            return f"日期校验{suffix}"
        if normalized == "amap__maps_weather":
            return f"天气数据结构化校验{suffix}"
        action = self._describe_tool_action(tool_name)
        return f"{action}结果{suffix}"

    def _contextualize_intent(self, query: str, analysis):
        """基于对话上下文对意图进行补充，处理如“信阳呢”这类省略问法。
        规则：
        - 若当前分类为 general，且命中 “<城市>呢” 模式，且历史中出现过天气查询，则将其视作天气查询。
        - 若未能从文本中获取城市，则回退使用最近一次天气查询的城市（若存在）。
        """
        try:
            text = (query or '').strip()
            if getattr(analysis, 'category', None) != 'general':
                return analysis
            m = re.match(r"^([\u4e00-\u9fa5]{2,8})(?:市)?呢$", text)
            if not m:
                return analysis
            city = m.group(1)
            # 历史中是否出现过天气工具调用
            had_weather = any((isinstance(m_, ToolMessage) and (m_.name == 'amap__maps_weather')) for m_ in self.conversation_history)
            if not had_weather and not self.session_context.get('last_weather_city'):
                return analysis
            # 规范化城市名（去掉“市”）
            if city.endswith('市') and len(city) > 1:
                city = city[:-1]
            # 修正分析意图与槽位
            analysis.category = 'weather'
            slots = getattr(analysis, 'slots', None)
            if isinstance(slots, dict):
                slots.setdefault('city', city or self.session_context.get('last_weather_city'))
                slots.setdefault('location', slots.get('city'))
            return analysis
        except Exception:
            return analysis


    async def intent_analysis_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        self._maybe_refresh_overrides()
        if state.get('analysis') and state.get('plan_shared'):
            return {}
        queue = config.get('configurable', {}).get('update_queue') if config else None
        latest_user = next((m for m in reversed(state.get('messages', [])) if isinstance(m, HumanMessage)), None)
        if not latest_user:
            return {}
        analysis = self.slot_filler.analyze(latest_user.content)
        raw_plan = self.slot_filler.generate_plan(
            analysis,
            {
                'geo_cache': self.session_context.get('geo_cache', {}),
                'station_codes': self.session_context.get('station_codes', {}),
            },
        )
        biased_plan = self._apply_strategy_bias(raw_plan, analysis.category)
        normalized_plan = self.plan_manager.prepare_initial_plan(biased_plan)
        normalized_plan = self._prune_plan_with_context(normalized_plan)
        # 域子图规划（等价重构阶段：追加且去重，不改变现有行为）
        try:
            analysis_dict = asdict(analysis)
            features = analysis_dict.get('features') or []
            category_label = analysis_dict.get('category') or '通用'
            feature_count = len(features)
            summary = f"解析需求，判定为【{category_label}】场景，抽取 {feature_count} 个要素"
            detail_payload = {
                "category": category_label,
                "intent": analysis_dict.get('intent'),
                "features": features,
                "next_step": "整理执行计划",
            }
            await self._record_progress_event(state, "intent_analysis", summary, status="completed", detail=detail_payload, queue=queue)
            triggers = getattr(self.slot_filler, "transit_keywords", ("公交", "地铁", "公共交通", "换乘"))
            oq = analysis_dict.get('original_query') or latest_user.content
            feats = analysis_dict.get('features') or []
            if any(k in oq for k in triggers):
                if '公交' not in feats:
                    feats.append('公交')
                analysis_dict['features'] = feats

            domain_plan, domain_matches = self.domain_planner.plan(analysis_dict, {
                'session_context': self.session_context
            })
            if domain_plan:
                normalized_plan = self._merge_plan_contributions(normalized_plan, domain_plan)
            # 日志输出命中的子图
            # 记录域规划遥测
            try:
                cid = self.last_query or latest_user.content
                self.telemetry_recorder.record_domain_plans(cid, domain_matches, domain_plan)
            except Exception:
                pass
            if domain_matches:
                lines = ['--- 🧭 [域规划] ---']
                lines.append('  命中子图: ' + ', '.join(f"{n}({sc:.2f})" for n, sc, _ in domain_matches))
                await self._log(queue, '\n'.join(lines))
        except Exception:
            pass

                # 基于配置的轻量 GEO/文本检索预取，暖启动 session 上下文
        try:
            cfg = getattr(self, 'prefetch_cfg', {}) or {}
            geo_cfg = (cfg.get('geo') or {})
            if geo_cfg.get('enabled', True):
                max_batch = int((geo_cfg.get('max_batch', 2) or 2))
                gc = self.session_context.get('geo_cache', {}) if isinstance(self.session_context, dict) else {}
                candidates: list[dict] = []
                for item in normalized_plan:
                    if not isinstance(item, dict):
                        continue
                    tool_full = item.get('tool')
                    if tool_full not in ('amap__maps_geo', 'amap__maps_text_search'):
                        continue
                    if item.get('status') == self.plan_manager.STATUS_SUCCEEDED:
                        continue
                    md = item.get('metadata') or {}
                    slot_key = md.get('slot_key') if isinstance(md, dict) else None
                    if slot_key and isinstance(gc, dict) and isinstance(gc.get(slot_key), dict) and gc.get(slot_key, {}).get('location'):
                        continue
                    if tool_full == 'amap__maps_geo' and isinstance(gc, dict):
                        addr = (item.get('args') or {}).get('address')
                        if isinstance(addr, str) and isinstance(gc.get(addr), dict) and gc.get(addr, {}).get('location'):
                            continue
                    candidates.append(item)
                    if len(candidates) >= max_batch:
                        break
                if candidates:
                    tasks = []
                    for it in candidates:
                        try:
                            tool_full = it.get('tool')
                            server, tool = tool_full.split('__', 1)
                            args = dict(it.get('args') or {})
                            tasks.append(self._call_tool_with_limiter(server, tool, args, label=tool_full))
                        except Exception:
                            continue
                    results = []
                    if tasks:
                        try:
                            import asyncio as _asyncio
                            results = await _asyncio.gather(*tasks, return_exceptions=True)
                        except Exception:
                            results = []
                    for it, raw in zip(candidates, results or []):
                        try:
                            if not isinstance(raw, dict):
                                continue
                            tool_full = it.get('tool')
                            args = dict(it.get('args') or {})
                            merged = await self.tool_runtime.post_process(tool_full, args, raw, self.session_context, it.get('metadata') or {})
                            if isinstance(merged, dict) and merged.get('success'):
                                it['status'] = self.plan_manager.STATUS_SUCCEEDED
                                try:
                                    it['last_result_excerpt'] = self._summarize(merged.get('result'))
                                except Exception:
                                    pass
                        except Exception:
                            continue
        except Exception:
            # 预取失败不影响主流程
            pass

        plan_summary = self._summarize_plan(latest_user.content, normalized_plan)
        messages: List[BaseMessage] = []
        if plan_summary:
            await self._log(queue, plan_summary)
            messages.append(SystemMessage(content=plan_summary))
        if normalized_plan:
            conversation_id = self.last_query or latest_user.content
            self.telemetry_recorder.record_plan(conversation_id, normalized_plan)
            self.telemetry_recorder.record_plan_state(
                conversation_id,
                'intent_analysis',
                self.plan_manager.telemetry_payload(normalized_plan),
            )
            await self._log_plan_overview(queue, normalized_plan, "分析阶段进度")
            total_steps = len(normalized_plan)
            pending_count = sum(1 for item in normalized_plan if item.get('status') == self.plan_manager.STATUS_PENDING)
            completed_count = sum(1 for item in normalized_plan if item.get('status') == self.plan_manager.STATUS_SUCCEEDED)
            next_step_hint = self._describe_next_plan_step(normalized_plan)
            detail_payload = {
                "total": total_steps,
                "pending": pending_count,
                "completed": completed_count,
            }
            if next_step_hint:
                detail_payload["next_step"] = next_step_hint
            summary = f"确认执行方案，包含 {total_steps} 步，待执行 {pending_count} 步"
            await self._record_progress_event(state, "plan_ready", summary, status="completed", detail=detail_payload, queue=queue)
        else:
            await self._record_progress_event(
                state,
                "plan_ready",
                "确认执行方案，当前无需新增计划",
                status="completed",
                detail={"total": 0, "next_step": "进入决策阶段"},
                queue=queue,
            )
        initial_hints = self.plan_manager.collect_hints(normalized_plan) if normalized_plan else []
        return {
            'analysis': asdict(analysis),
            'plan': normalized_plan,
            'plan_shared': bool(messages),
            'messages': messages,
            'pending_tool_hints': initial_hints,
        }

    async def subgraph_orchestrator_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        self._maybe_refresh_overrides()
        queue = config.get("configurable", {}).get("update_queue") if config else None
        analysis = state.get("analysis") or {}
        if not isinstance(analysis, dict):
            return {"plan_delta": [], "plan_working": []}
        session_ctx = state.get("session_ctx") if isinstance(state.get("session_ctx"), dict) else self.session_context
        plan_snapshot = list(state.get("plan", []))
        cfg = getattr(self, "prefetch_cfg", {}) or {}
        domain_started_at = time.perf_counter()
        updated_plan, merged_session, outputs, logs, plan_contrib = await self.domain_runner.run(analysis, plan_snapshot, session_ctx, cfg)
        domain_duration = time.perf_counter() - domain_started_at
        for line in logs:
            if line:
                await self._log_update("log", line, queue)
        subgraph_outputs = dict(state.get("subgraph_outputs") or {})
        for key, value in outputs.items():
            if value is not None:
                subgraph_outputs[key] = value
        conversation_id = self.last_query or (state.get("messages")[0].content if state.get("messages") else "unknown")
        self.telemetry_recorder.record_plan_state(
            conversation_id,
            "domain_runtime",
            {
                "duration": round(domain_duration, 3),
                "pending": sum(
                    1
                    for item in updated_plan
                    if isinstance(item, dict) and item.get("status") == self.plan_manager.STATUS_PENDING
                ),
            },
        )
        if isinstance(merged_session, dict):
            if self._baseline_max_parallel is not None and "plan_parallel_baseline" not in merged_session:
                merged_session["plan_parallel_baseline"] = self._baseline_max_parallel
            if self.max_parallel_tools is not None:
                merged_session.setdefault("plan_critic_parallel_limit", self.max_parallel_tools)
        if session_ctx is self.session_context:
            self.session_context = self.session_context_model.bind(merged_session)
        return {
            "plan_working": updated_plan,
            "plan_delta": plan_contrib,
            "session_ctx": merged_session,
            "subgraph_outputs": subgraph_outputs,
        }

    async def plan_critic_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        self._maybe_refresh_overrides()
        queue = config.get("configurable", {}).get("update_queue") if config else None
        analysis = state.get("analysis") or {}
        session_ctx = state.get("session_ctx") if isinstance(state.get("session_ctx"), dict) else self.session_context
        merged_session = session_ctx
        updated_plan = list(state.get("plan_working") or [])
        plan_contrib = list(state.get("plan_delta") or [])
        subgraph_outputs = dict(state.get("subgraph_outputs") or {})
        critic_notes: List[str] = list(state.get("plan_critic_notes") or [])
        critic_context: Dict[str, Any] = dict(state.get("plan_critic_context") or {})
        critic_detail: Dict[str, Any] = {}
        decision = None
        conversation_id = self.last_query or (state.get("messages")[0].content if state.get("messages") else "unknown")

        if not isinstance(merged_session, dict):
            merged_session = {}

        if self.plan_critic_enabled and self.plan_critic and updated_plan:
            needs_critic = any(
                isinstance(item, dict)
                and item.get("status") in {self.plan_manager.STATUS_PENDING, self.plan_manager.STATUS_FAILED}
                for item in updated_plan
            )
            pending_count = sum(
                1
                for item in updated_plan
                if isinstance(item, dict) and item.get("status") == self.plan_manager.STATUS_PENDING
            )
            if pending_count <= 1:
                needs_critic = False
            elif (
                self.max_parallel_tools is not None
                and self.plan_critic.max_parallel_ceiling is not None
                and self.max_parallel_tools >= self.plan_critic.max_parallel_ceiling
                and pending_count <= 2
            ):
                needs_critic = False

            if needs_critic:
                signature = self._plan_critic_signature(updated_plan)
                if signature != self._last_plan_critic_signature:
                    try:
                        critic_started_at = time.perf_counter()
                        decision = await self.plan_critic.evaluate(
                            query=self.last_query or analysis.get("original_query", ""),
                            plan=updated_plan,
                            analysis=analysis,
                            session=merged_session,
                            subgraph_outputs=subgraph_outputs,
                        )
                        critic_duration = time.perf_counter() - critic_started_at
                        self.telemetry_recorder.record_plan_state(
                            conversation_id,
                            "plan_critic_runtime",
                            {
                                "duration": round(critic_duration, 3),
                                "pending": pending_count,
                            },
                        )
                    except Exception as exc:
                        await self._log_update("log", f"  -> [PlanCritic] 调整失败: {exc!r}", queue)
                        decision = None

                    if decision:
                        previous_parallel = self.max_parallel_tools
                        plan_changed = bool(decision.plan and decision.plan != updated_plan)
                        target_parallel = decision.max_parallel
                        baseline_limit = self._baseline_max_parallel
                        if target_parallel is not None and baseline_limit is not None:
                            target_parallel = max(target_parallel, baseline_limit)
                        concurrency_changed = False
                        if target_parallel is not None and target_parallel != previous_parallel:
                            self.max_parallel_tools = target_parallel
                            self.concurrency.set_limit("tool", target_parallel)
                            if hasattr(self, "_current_concurrency_config"):
                                self._current_concurrency_config["tool_limit"] = target_parallel
                            critic_detail["max_parallel"] = {
                                "previous": previous_parallel,
                                "current": target_parallel,
                            }
                            concurrency_changed = True
                        if plan_changed:
                            updated_plan = decision.plan
                        critic_notes = list(decision.notes)
                        if decision.context:
                            critic_detail["context"] = decision.context
                        if decision.adjustments.get("promoted"):
                            critic_detail["promoted"] = decision.adjustments["promoted"]
                        if decision.adjustments.get("deferred"):
                            critic_detail["deferred"] = decision.adjustments["deferred"]
                        if critic_notes:
                            critic_detail["notes"] = critic_notes

                        if plan_changed or concurrency_changed or critic_notes:
                            summary_parts: List[str] = []
                            if concurrency_changed:
                                summary_parts.append(f"并行上限调整为 {self.max_parallel_tools}")
                            if decision.adjustments.get("promoted"):
                                summary_parts.append(
                                    "提升优先级: " + ", ".join(decision.adjustments["promoted"])
                                )
                            if decision.adjustments.get("deferred"):
                                summary_parts.append(
                                    "延后任务: " + ", ".join(decision.adjustments["deferred"])
                                )
                            if not summary_parts and critic_notes:
                                summary_parts.append("复核计划权重")
                            summary = "；".join(summary_parts) if summary_parts else "计划审校完成"
                            await self._record_progress_event(
                                state,
                                "plan_critique",
                                summary,
                                status="completed",
                                detail={**critic_detail, "next_step": "模型路由"},
                                queue=queue,
                            )

                            telemetry_payload: Dict[str, Any] = {
                                "plan_changed": plan_changed,
                                "concurrency_changed": concurrency_changed,
                                "promoted": decision.adjustments.get("promoted"),
                                "deferred": decision.adjustments.get("deferred"),
                                "notes": critic_notes or None,
                                "signature": self._plan_critic_signature(updated_plan),
                            }
                            if concurrency_changed and "max_parallel" in critic_detail:
                                telemetry_payload["max_parallel"] = critic_detail["max_parallel"]
                            pending_tools = [
                                item.get("tool")
                                for item in updated_plan
                                if isinstance(item, dict) and item.get("status") == self.plan_manager.STATUS_PENDING
                            ]
                            if pending_tools:
                                telemetry_payload["pending_tools"] = pending_tools
                            failed_tools = [
                                item.get("tool")
                                for item in updated_plan
                                if isinstance(item, dict) and item.get("status") == self.plan_manager.STATUS_FAILED
                            ]
                            if failed_tools:
                                telemetry_payload["failed_tools"] = failed_tools
                            if decision.context:
                                telemetry_payload["context"] = decision.context
                            cleaned_payload = {
                                k: v
                                for k, v in telemetry_payload.items()
                                if v not in (None, [], {})
                            }
                            self.telemetry_recorder.record_plan_critic(conversation_id, cleaned_payload)
                            for note in critic_notes:
                                await self._log_update("log", f"  -> [PlanCritic] {note}", queue)

                        critic_context = {
                            "timestamp": time.time(),
                            "max_parallel": self.max_parallel_tools,
                            "promoted": decision.adjustments.get("promoted"),
                            "deferred": decision.adjustments.get("deferred"),
                            "notes": critic_notes,
                            "signature": telemetry_payload.get("signature"),
                            "concurrency_changed": concurrency_changed,
                        }

                        if concurrency_changed and isinstance(merged_session, dict):
                            merged_session["plan_critic_parallel_limit"] = self.max_parallel_tools
                        self._last_plan_critic_signature = self._plan_critic_signature(updated_plan)
                    else:
                        self._last_plan_critic_signature = signature
                else:
                    decision = None
            else:
                self._last_plan_critic_signature = None
        else:
            self._last_plan_critic_signature = None

        if isinstance(merged_session, dict):
            if critic_notes:
                merged_session["plan_critic_notes"] = critic_notes
            else:
                merged_session.pop("plan_critic_notes", None)

        if merged_session is self.session_context:
            self.session_context = self.session_context_model.bind(merged_session)

        return {
            "plan_working": updated_plan,
            "plan_delta": plan_contrib,
            "session_ctx": merged_session,
            "subgraph_outputs": subgraph_outputs,
            "plan_critic_notes": critic_notes,
            "plan_critic_context": critic_context,
        }

    async def plan_consolidator_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        base_plan = list(state.get("plan", []))
        working_plan = state.get("plan_working") or []
        delta_plan = state.get("plan_delta") or []
        merged = base_plan
        if working_plan:
            merged = self.plan_manager.merge_plan(merged, working_plan)
        if delta_plan:
            merged = self.plan_manager.merge_plan(merged, delta_plan)
        merged = self._prune_plan_with_context(merged)
        return {
            "plan": merged,
            "plan_working": [],
            "plan_delta": [],
        }

    async def model_selection_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        self._maybe_refresh_overrides()
        queue = config.get("configurable", {}).get("update_queue") if config else None
        analysis = state.get("analysis") or {}
        category = analysis.get('category') if isinstance(analysis, dict) else None
        features = []
        if isinstance(analysis, dict):
            raw_features = analysis.get("features")
            if isinstance(raw_features, list):
                features = [str(item) for item in raw_features if isinstance(item, str)]
        decision = self.model_policy.select_model(category, features, self.llm_manager)
        if category:
            reason = decision.reason or f"类别 {category} 使用 {decision.new_model}"
        else:
            reason = decision.reason or "保持默认模型"
        conversation_id = self.last_query or (state.get("messages")[0].content if state.get("messages") else "unknown")
        if decision.applied and reason:
            await self._log_update("log", f"  -> [模型路由] {reason}", queue)
        self.telemetry_recorder.record_model_decision(
            conversation_id,
            {
                "applied": decision.applied,
                "previous": decision.previous_model,
                "current": decision.new_model,
                "reason": reason,
                "category": category,
                "features": features or None,
            },
        )
        return {}

    def _sorted_tools_for_llm(self, category: Optional[str]) -> List[Dict[str, Any]]:
        ranked_tools: List[Tuple[float, Dict[str, Any]]] = []
        for server, tool_dict in self.mcp_manager.tools_cache.items():
            for tool_name, info in tool_dict.items():
                full_name = f"{server}__{tool_name}"
                if self.tool_runtime.is_disabled(full_name):
                    continue
                bias = self.strategy_store.tool_bias(full_name, category)
                command_meta = self.command_registry.get(full_name)
                description = command_meta.description or info.get('description')
                parameters = command_meta.parameters if command_meta.parameters else info.get('schema')
                function_entry: Dict[str, Any] = {
                    'name': full_name,
                    'description': description,
                    'parameters': parameters,
                }
                label = self._tool_label(full_name)
                if label:
                    function_entry['label'] = label
                if command_meta.examples:
                    function_entry['examples'] = command_meta.examples
                ranked_tools.append((bias, {
                    'type': 'function',
                    'function': function_entry,
                }))
        ranked_tools.sort(key=lambda item: item[0], reverse=True)
        return [spec for _, spec in ranked_tools]

    def _tool_label(self, tool_name: Optional[str]) -> Optional[str]:
        candidates: List[str] = []
        normalized = self._normalize_tool_name(tool_name)
        if normalized:
            candidates.append(normalized)
            candidates.append(normalized.replace("__", "."))
        if isinstance(tool_name, str) and tool_name:
            candidates.append(tool_name)

        for key in candidates:
            if key in self.tool_action_overrides:
                return self.tool_action_overrides[key]
        for key in candidates:
            label = self.command_registry.label(key)
            if label:
                return label
        return None

    def _apply_strategy_bias(self, plan: List[Dict[str, Any]], category: Optional[str]) -> List[Dict[str, Any]]:
        adjusted: List[Dict[str, Any]] = []
        for item in plan:
            entry = dict(item)
            bias = self.strategy_store.tool_bias(entry.get('tool', ''), category)
            entry['adjusted_priority'] = round(entry.get('priority', 0.0) + bias, 4)
            adjusted.append(entry)
        adjusted.sort(key=lambda x: x.get('adjusted_priority', x.get('priority', 0.0)), reverse=True)
        return adjusted

    def _merge_plan_contributions(self, base_plan: List[Dict[str, Any]], *chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        merged = list(base_plan or [])
        for chunk in chunks:
            if chunk:
                merged = self.plan_manager.merge_plan(merged, chunk)
        return merged

    def _record_parallel_batch_metrics(
        self,
        calls: List[Dict[str, Any]],
        max_parallel: Optional[int],
        duration: float,
    ) -> None:
        if not calls:
            return
        server_name = "unknown"
        tool_names: List[str] = []
        for call in calls:
            name = call.get("name") if isinstance(call, dict) else getattr(call, "name", None)
            if isinstance(name, str):
                tool_names.append(name)
                if server_name == "unknown" and "__" in name:
                    server_name = name.split("__", 1)[0]
        info = {
            "server": server_name,
            "batch_size": len(calls),
            "tools": tool_names,
            "duration": round(duration, 4),
        }
        if isinstance(max_parallel, int) and max_parallel > 0:
            info["limit"] = max_parallel
        if self.last_query:
            info["conversation_id"] = self.last_query
        self.telemetry_recorder.record_parallel_batch(info)

    def _summarize_plan(self, query: str, plan: List[Dict[str, Any]]) -> str:
        if not plan:
            return ''
        lines = ["⚙️ 规划摘要", f"- 用户需求: {query}"]
        for idx, item in enumerate(plan[:6], start=1):
            tool_name = item.get('tool', '')
            label = self._tool_label(self._normalize_tool_name(tool_name)) or tool_name.replace('__', '.')
            args_preview = json.dumps(item.get('args', {}), ensure_ascii=False)
            priority = item.get('adjusted_priority', item.get('priority', 0.0))
            status_key = item.get('status', self.plan_manager.STATUS_PENDING)
            status_text = self.plan_manager.status_label(status_key)
            lines.append(f'- 步骤{idx}: {label} ({status_text}，优先级 {priority:.2f}) -> {args_preview}')
            if status_key == self.plan_manager.STATUS_FAILED and item.get('last_error'):
                error = str(item['last_error'])
                snippet = error if len(error) <= 60 else f"{error[:57]}..."
                lines.append(f'  · 上次错误: {snippet}')
        if len(plan) > 6:
            lines.append(f'- 其余 {len(plan) - 6} 个步骤已记录，将在需要时并行执行。')
        lines.append('- 原则: 避免串行重复调用，按优先级并行完成目标。')
        return '\n'.join(lines)



    def _plan_overview_signature(self, plan: List[Dict[str, Any]]) -> Optional[str]:
        if not plan:
            return None
        try:
            return json.dumps(plan, ensure_ascii=False, sort_keys=True)
        except TypeError:
            serialized: List[Any] = []
            for item in plan:
                if isinstance(item, dict):
                    serialized.append({key: str(value) for key, value in item.items()})
                else:
                    serialized.append(str(item))
            return json.dumps(serialized, ensure_ascii=False, sort_keys=True)

    def _plan_critic_signature(self, plan: List[Dict[str, Any]]) -> Optional[str]:
        if not plan:
            return None
        snapshot: List[Dict[str, Any]] = []
        try:
            for item in plan:
                if not isinstance(item, dict):
                    continue
                tool = item.get("tool")
                status = item.get("status")
                priority = item.get("adjusted_priority", item.get("priority", 0.0))
                attempts = item.get("attempts", 0)
                error_type = item.get("last_error_type") or item.get("last_error")
                snapshot.append(
                    {
                        "tool": tool,
                        "status": status,
                        "priority": round(float(priority or 0.0), 4),
                        "attempts": int(attempts or 0),
                        "error": error_type,
                    }
                )
            snapshot.sort(key=lambda x: (str(x.get("tool")), str(x.get("status"))))
            return json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
        except Exception:
            return None

    def _resolve_plan_type(self, item: Dict[str, Any]) -> Optional[str]:
        metadata = item.get("metadata") or {}
        plan_type = metadata.get("type")
        if plan_type:
            return plan_type
        tool_name = item.get("tool")
        if not tool_name:
            return None
        return self.plan_type_overrides.get(tool_name)

    def _render_progress_block(self, plan: List[Dict[str, Any]]) -> str:
        if not plan:
            return ""
        completed_counts: Dict[str, int] = {}
        pending = 0
        failed = 0
        for entry in plan:
            status = entry.get("status", PLAN_STATUS_PENDING)
            if status == PLAN_STATUS_COMPLETED:
                plan_type = self._resolve_plan_type(entry)
                if plan_type:
                    completed_counts[plan_type] = completed_counts.get(plan_type, 0) + 1
            elif status == PLAN_STATUS_FAILED:
                failed += 1
            else:
                pending += 1
        collected_parts: List[str] = []
        seen_types: set[str] = set()
        for type_key, label in self.plan_type_labels.items():
            count = completed_counts.get(type_key)
            if count:
                collected_parts.append(f"{label}:{count}")
                seen_types.add(type_key)
        for type_key, count in completed_counts.items():
            if type_key in seen_types:
                continue
            label = self.plan_type_labels.get(type_key, type_key)
            collected_parts.append(f"{label}:{count}")
        if not collected_parts and pending == 0 and failed == 0:
            return ""
        lines = ["📈 进度概览"]
        if collected_parts:
            lines.append(f"- 已收集: {', '.join(collected_parts)}")
        lines.append(f"- 待处理步骤: {pending}")
        if failed:
            lines.append(f"- 需关注步骤: {failed}")
        return "\n".join(lines)

    def _format_plan_item(self, item: Dict[str, Any]) -> str:
        tool_name = (item.get("tool") or "").replace("__", ".")
        preview = json.dumps(item.get("args", {}), ensure_ascii=False)
        return f"{tool_name} -> {preview}"

    def _render_plan_state_lists(self, plan: List[Dict[str, Any]]) -> str:
        if not plan:
            return ""
        completed: List[str] = []
        pending: List[str] = []
        failed: List[str] = []
        for entry in plan:
            status = entry.get("status", PLAN_STATUS_PENDING)
            formatted = self._format_plan_item(entry)
            if status == PLAN_STATUS_COMPLETED:
                completed.append(formatted)
            elif status == PLAN_STATUS_FAILED:
                failed.append(formatted)
            else:
                pending.append(formatted)
        lines = ["📋 计划状态"]
        def summarise(kind: str, items: List[str], icon: str) -> None:
            if not items:
                return
            lines.append(f"- {icon} {kind}({len(items)}):")
            for entry in items:
                lines.append(f"  - {entry}")
        summarise("已完成", completed, "✅")
        summarise("待执行", pending, "⏳")
        summarise("需关注", failed, "⚠️")
        if len(lines) == 1:
            return ""
        return "\n".join(lines)

    def _describe_next_plan_step(self, plan: List[Dict[str, Any]]) -> Optional[str]:
        for entry in plan:
            if not isinstance(entry, dict):
                continue
            status = entry.get('status', PLAN_STATUS_PENDING)
            if status != PLAN_STATUS_PENDING:
                continue
            args = entry.get('args') if isinstance(entry.get('args'), dict) else {}
            plan_type = self._resolve_plan_type(entry)
            label = self.plan_type_labels.get(plan_type, plan_type) if plan_type else None
            target = None
            if isinstance(args, dict):
                for key in ('city', 'address', 'keywords', 'destination', 'origin', 'station'):
                    value = args.get(key)
                    if isinstance(value, str) and value.strip():
                        target = value.strip()
                        break
            if label and target:
                return f"推进 {target} 的{label}"
            if label:
                return f"推进{label}步骤"
            if target:
                return f"推进与 {target} 相关的任务"
        return None

    async def _log_plan_overview(self, queue: Optional[asyncio.Queue], plan: List[Dict[str, Any]], stage: str) -> None:
        if not plan:
            return
        signature = self._plan_overview_signature(plan)
        if stage == "决策前进度" and signature is not None and signature == self._last_plan_overview_signature:
            return
        progress_block = self._render_progress_block(plan)
        plan_state_block = self._render_plan_state_lists(plan)
        if not progress_block and not plan_state_block:
            return
        await self._log(queue, f"--- 📊 {stage} ---")
        if progress_block:
            await self._log(queue, progress_block)
        if plan_state_block:
            await self._log(queue, plan_state_block)
        if signature is not None:
            self._last_plan_overview_signature = signature
            self._last_plan_overview_stage = stage

    async def validator_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        queue = config.get('configurable', {}).get('update_queue')
        should_loop = state.get('last_cycle_had_tools', False)
        if not should_loop:
            return {'validation_feedback': [], 'last_cycle_had_tools': False}
        ai_message, tool_messages = self._find_last_tool_cycle(state)
        if not ai_message or not tool_messages:
            return {'validation_feedback': [], 'last_cycle_had_tools': False}
        tool_calls = self._get_tool_calls_from_message(ai_message)
        feedback: List[Dict[str, Any]] = []
        analysis = state.get('analysis') or {}
        category = analysis.get('category') if isinstance(analysis, dict) else None

        for tool_msg in tool_messages:
            original_call = next((tc for tc in tool_calls if tc.get('id') == tool_msg.tool_call_id), None)
            if not original_call:
                continue
            try:
                parsed = json.loads(tool_msg.content)
            except (json.JSONDecodeError, TypeError):
                feedback.append({
                    'tool': tool_msg.name,
                    'is_valid': False,
                    'issues': ['工具返回无法解析为JSON'],
                    'reason': '返回内容格式异常',
                })
                continue
            verdict = self._evaluate_tool_response(original_call.get('name', ''), parsed)
            feedback.append({
                'tool': original_call.get('name', ''),
                'is_valid': verdict['is_valid'],
                'issues': verdict['issues'],
                'reason': verdict['reason'],
            })
            self.strategy_store.record_outcome(
                original_call.get('name', ''),
                category,
                verdict['is_valid'],
            )


        if feedback:
            lines = ['\n--- ✅ [验证反馈] ---']
            for item in feedback:
                status = '通过' if item['is_valid'] else '需关注'
                lines.append(f"  -> {item['tool'].replace('__', '.')}: {status}")
                if item.get('reason'):
                    lines.append(f"     · {item['reason']}")
                for issue in item.get('issues', []):
                    lines.append(f"     · {issue}")
            await self._log_update('log', '\n'.join(lines), queue)
            valid_count = sum(1 for item in feedback if item.get('is_valid'))
            validation_summaries = [
                self._describe_validation_outcome(item.get('tool'), bool(item.get('is_valid')))
                for item in feedback
            ]
            validation_summary = '；'.join(validation_summaries) if validation_summaries else f"完成 {len(feedback)} 项结果验证"
            next_step_hint = "准备生成最终回答" if valid_count == len(feedback) else "根据反馈进行修正"
            await self._record_progress_event(
                state,
                "validation",
                validation_summary,
                status="completed",
                detail={
                    "total": len(feedback),
                    "passed": valid_count,
                    "issues": len(feedback) - valid_count,
                    "next_step": next_step_hint,
                },
                queue=queue,
            )
            pass

    def should_continue(self, state: AgentState, config: RunnableConfig) -> str:
        return "continue" if self._get_tool_calls_from_message(state['messages'][-1]) else "end"
    def check_for_stagnation(self, state: AgentState, config: RunnableConfig) -> str:
        failures = state.get('consecutive_failures', 0)
        if failures >= self.max_consecutive_failures:
            state['stagnation_reason'] = f"连续失败达到 {failures} 次上限。"
            return "stagnate"

        history = state.get('call_history', [])
        
        # 1. 检查短期内的完全重复调用 (签名完全一致)
        if len(history) >= self.repetition_window and any(c > 1 for c in Counter(history[-self.repetition_window:]).values()):
            state['stagnation_reason'] = f"在最近 {self.repetition_window} 次调用中检测到完全重复的调用。"
            return "stagnate"
            
        # 2. 新增：检查低效的串行调用模式
        tool_name_history = [call.split('|')[0] for call in history]
        policy = self.tool_runtime.repetition_policy
        threshold = max(policy.threshold, 1)
        check_span = 2 * threshold if threshold else len(tool_name_history)
        check_window = tool_name_history[-check_span:] if check_span else tool_name_history
        tool_counts = Counter(check_window)

        for tool_name, count in tool_counts.items():
            if tool_name in policy.patterns and count > threshold:
                state['stagnation_reason'] = (
                    f"检测到低效模式：工具 '{tool_name.replace('__','.')}' 在短期内被连续调用 {count} 次，超过了 {threshold} 次的阈值。"
                )
                return "stagnate"

        return "continue"

    async def router_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        state['stagnation_reason'] = None
        queue = config.get('configurable', {}).get('update_queue')
        await self._log_plan_overview(queue, state.get('plan', []), "决策前进度")
        await self._log_update('progress', '🧠 正在思考...', queue)

        now = time.perf_counter()
        cycle_start = state.get('cycle_start_time')
        current_cycle = int(state.get('cycle_count', 0))
        if cycle_start is not None and current_cycle >= 1:
            duration = max(now - cycle_start, 0.0)
            await self._log_update('log', f"⏱️ 第{current_cycle}轮耗时: {duration:.2f} 秒", queue)
        if current_cycle >= 1:
            next_cycle_index = current_cycle + 1
        else:
            next_cycle_index = 1
        log_lines = ['\n--- 🧠 [路由节点] ---']
        relevant_messages: List[BaseMessage] = []
        if state['messages']:
            relevant_messages.append(state['messages'][0])
            if len(state['messages']) > 1:
                relevant_messages.append(state['messages'][1])
            if len(state['messages']) > 3:
                relevant_messages.extend(state['messages'][-2:])
        log_lines.append(f"  -> 输入: (共 {len(state['messages'])} 条消息)")
        unique_msgs_for_log: List[BaseMessage] = []
        for msg in relevant_messages:
            if msg not in unique_msgs_for_log:
                unique_msgs_for_log.append(msg)
        is_first_round = len(state['messages']) <= 2
        # 抑制重复的 Human 日志：仅首轮展示，后续若内容未变则隐藏
        latest_human = next((m for m in reversed(state['messages']) if isinstance(m, HumanMessage)), None)
        human_sig = (latest_human.content.strip() if isinstance(latest_human, HumanMessage) and isinstance(latest_human.content, str) else None)
        suppress_human = (not is_first_round and human_sig and getattr(self, "_last_router_human_sig", None) == human_sig)
        for msg in unique_msgs_for_log:
            if isinstance(msg, SystemMessage) and not is_first_round:
                continue
            if suppress_human and isinstance(msg, HumanMessage) and msg is latest_human:
                continue
            log_lines.append(self._summarize_message_for_log(msg))
        if human_sig:
            self._last_router_human_sig = human_sig
        critic_ctx = state.get('plan_critic_context')
        if isinstance(critic_ctx, dict) and critic_ctx:
            summary_bits: List[str] = []
            mp = critic_ctx.get('max_parallel')
            if isinstance(mp, int):
                summary_bits.append(f"并行上限 {mp}")
            promoted = critic_ctx.get('promoted')
            if promoted:
                summary_bits.append("提升 " + ", ".join(promoted))
            deferred = critic_ctx.get('deferred')
            if deferred:
                summary_bits.append("延后 " + ", ".join(deferred))
            notes = critic_ctx.get('notes')
            if notes and not (promoted or deferred):
                summary_bits.extend(notes)
            if summary_bits:
                log_lines.append("  -> 计划审校: " + "；".join(summary_bits))
        analysis = state.get('analysis') or {}
        category = analysis.get('category') if isinstance(analysis, dict) else None
        pending_hints = list(state.get('pending_tool_hints', []))
        plan_hints = self.plan_manager.collect_hints(state.get('plan', []))
        for hint in plan_hints:
            if hint not in pending_hints:
                pending_hints.append(hint)
        hint_messages: List[BaseMessage] = []
        if pending_hints:
            sig = '|'.join(sorted(pending_hints))
            if sig != (self._last_hint_signature or ''):
                self._last_hint_signature = sig
                hint_messages.append(SystemMessage(content='\n'.join(pending_hints)))
                show = ', '.join(pending_hints[:3])
                more = len(pending_hints) - 3
                suffix = f" (+{more} 项)" if more > 0 else ''
                log_lines.append(f"  -> 计划提示: {show}{suffix}")
        tools_for_llm = self._sorted_tools_for_llm(category)
        response = await self.llm_manager.tool_router_completion(
            messages=state['messages'] + hint_messages,
            tools=tools_for_llm,
        )
        tool_calls = self._get_tool_calls_from_message(response)
        if tool_calls:
            tool_names = [tc.get('name', 'unknown_tool').replace('__', '.') for tc in tool_calls]
            log_lines.append(f"  <- 决策: 调用工具 -> [{', '.join(tool_names)}]")
        else:
            log_lines.append('  <- 决策: 信息充足，生成最终回答')
            await self._log_update('progress', '💬 正在生成最终回答...', queue)
            await self._record_progress_event(
                state,
                "finalizing",
                "汇总信息，准备生成最终答复",
                status="in_progress",
                detail={
                    "next_step": "输出最终回答",
                },
                queue=queue,
            )
        await self._log_update('log', '\n'.join(log_lines), queue)
        return {
            'messages': [response],
            'pending_tool_hints': [],
            'last_cycle_had_tools': bool(tool_calls),
            'cycle_start_time': now,
            'cycle_count': next_cycle_index,
        }

    def _group_tool_calls_by_server(self, tool_calls: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for call in tool_calls or []:
            if isinstance(call, dict):
                name = call.get('name')
            else:
                name = getattr(call, 'name', None)
            if isinstance(name, str) and '__' in name:
                server = name.split('__', 1)[0]
            else:
                server = 'unknown'
            groups.setdefault(server, []).append(call)
        return groups

    async def _execute_tool_group(self, calls: List[Dict[str, Any]], plan_snapshot: List[Dict[str, Any]], max_parallel: Optional[int]) -> List[tuple[Dict, ToolMessage]]:
        results: List[tuple[Dict, ToolMessage]] = []
        if not calls:
            return results
        used_plan_signatures: Set[str] = set()
        limit = max_parallel
        tool_limit = self.concurrency.limit_for("tool") if hasattr(self, "concurrency") and self.concurrency else None
        if isinstance(tool_limit, int) and tool_limit > 0:
            if isinstance(limit, int) and limit > 0:
                limit = min(limit, tool_limit)
            else:
                limit = tool_limit
        if isinstance(limit, int) and limit > 0:
            for i in range(0, len(calls), limit):
                chunk = calls[i:i + limit]
                tasks = [self._run_tool_with_limit(tc, plan_snapshot, used_plan_signatures) for tc in chunk]
                start = time.perf_counter()
                part = await asyncio.gather(*tasks)
                duration = time.perf_counter() - start
                self._record_parallel_batch_metrics(chunk, limit, duration)
                results.extend(part)
        else:
            tasks = [self._run_tool_with_limit(tc, plan_snapshot, used_plan_signatures) for tc in calls]
            if tasks:
                start = time.perf_counter()
                results = await asyncio.gather(*tasks)
                duration = time.perf_counter() - start
                self._record_parallel_batch_metrics(calls, None, duration)
        return results

    async def _run_tool_with_limit(self, tool_call: Dict[str, Any], plan_snapshot: List[Dict[str, Any]], used_plan_signatures: Set[str]) -> tuple[Dict, ToolMessage]:
        return await self._execute_single_tool(tool_call, plan_snapshot, used_plan_signatures)

    async def _call_tool_with_limiter(
        self,
        server_name: str,
        tool_name: str,
        tool_args: Dict[str, Any],
        *,
        label: Optional[str] = None,
    ) -> Dict[str, Any]:
        label = label or f"{server_name}__{tool_name}"
        coro = self._execute_mcp_call(server_name, tool_name, tool_args)
        if hasattr(self, "concurrency") and self.concurrency:
            return await self.concurrency.run("tool", coro, label=label)
        return await coro

    async def _execute_mcp_call(self, server_name: str, tool_name: str, tool_args: Dict[str, Any]) -> Dict[str, Any]:
        return await self.mcp_manager.call_tool(server_name, tool_name, tool_args)

    def _timeout_hint(self, kind: str) -> str:
        timeout = None
        if hasattr(self, "concurrency") and self.concurrency:
            timeout = self.concurrency.timeout_for(kind)
        if isinstance(timeout, (int, float)) and timeout > 0:
            if timeout >= 1:
                return f"{timeout:.0f}s"
            return f"{timeout:.2f}s"
        return "未设定"

    async def _execute_single_tool(self, tool_call: Dict[str, Any], plan_snapshot: List[Dict[str, Any]], used_plan_signatures: Set[str]) -> tuple[Dict, ToolMessage]:
        # Normalize OpenAI function-style tool calls to name/args
        if isinstance(tool_call, dict) and 'function' in tool_call and isinstance(tool_call.get('function'), dict):
            fn = tool_call.get('function') or {}
            name = fn.get('name')
            args = fn.get('arguments')
            if isinstance(args, str):
                try:
                    import json as _json
                    args = _json.loads(args)
                except Exception:
                    args = {}
            elif not isinstance(args, dict):
                args = {}
            tool_call['name'] = name
            tool_call['args'] = args
        tool_id = tool_call.get("id")
        tool_name_full = tool_call.get("name")
        if isinstance(tool_name_full, str) and '__' not in tool_name_full and '.' in tool_name_full:
            tool_name_full = tool_name_full.replace('.', '__', 1)
            try:
                tool_call['name'] = tool_name_full
            except Exception:
                pass
        tool_args = tool_call.get("args", {}) or {}
        plan_metadata = self._lookup_plan_metadata(tool_name_full, tool_args, plan_snapshot)
        log_entry: Dict[str, Any] = {"call": "无效调用", "args": tool_args, "result": "", "metrics": {}}

        if not tool_name_full or "__" not in tool_name_full:
            error_msg = f"无效的工具调用格式: {tool_name_full}"
            result = {"success": False, "error": error_msg, "error_type": "INVALID_TOOL_NAME"}
            payload = json.dumps(result, ensure_ascii=False)
            log_entry["result"] = payload
            log_entry["metrics"] = {
                "tool": tool_name_full or "unknown",
                "server": "unknown",
                "success": False,
                "error_type": "INVALID_TOOL_NAME",
                "response_time": None,
                "timestamp": None,
            }
            return log_entry, ToolMessage(content=payload, tool_call_id=tool_id, name=tool_name_full or "invalid")

        server_name, tool_name = tool_name_full.split("__", 1)
        prepare_fn = getattr(self.tool_runtime, "prepare_invocation", None)
        if callable(prepare_fn):
            tool_args, preflight_result = prepare_fn(tool_name_full, tool_args, self.session_context)
        else:
            preflight_result = None
        if preflight_result is not None:
            payload = json.dumps(preflight_result, ensure_ascii=False)
            log_entry.update({
                "call": f"{server_name}.{tool_name}",
                "args": tool_args,
                "result": payload,
                "metrics": {
                    "tool": tool_name_full,
                    "server": server_name,
                    "success": bool(preflight_result.get("success")),
                    "error_type": preflight_result.get("error_type"),
                    "response_time": None,
                    "timestamp": None,
                },
            })
            return log_entry, ToolMessage(content=payload, tool_call_id=tool_id, name=tool_name_full)

        # 预校验：驾车/步行/骑行必须具备坐标，并按阈值限制超长距离（跨城守卫）
        try:
            if server_name == 'amap' and tool_name in ('maps_direction_driving', 'maps_direction_walking', 'maps_direction_bicycling', 'maps_direction_transit_integrated'):
                def _is_latlng(v):
                    if not isinstance(v, str) or ',' not in v:
                        return False
                    try:
                        a,b = v.split(',',1)
                        float(a.strip()); float(b.strip())
                        return True
                    except Exception:
                        return False
                # 坐标前置校验与会话补齐
                if not _is_latlng(tool_args.get('origin')) or not _is_latlng(tool_args.get('destination')):
                    oc = (self.session_context.get('geo_cache', {}) or {}).get('origin', {}) if isinstance(self.session_context, dict) else {}
                    dc = (self.session_context.get('geo_cache', {}) or {}).get('destination', {}) if isinstance(self.session_context, dict) else {}
                    o_fix = oc.get('location'); d_fix = dc.get('location')
                    if _is_latlng(o_fix) and not _is_latlng(tool_args.get('origin')):
                        tool_args['origin'] = o_fix
                    if _is_latlng(d_fix) and not _is_latlng(tool_args.get('destination')):
                        tool_args['destination'] = d_fix
                if not _is_latlng(tool_args.get('origin')) or not _is_latlng(tool_args.get('destination')):
                    label = {'maps_direction_driving':'驾车','maps_direction_walking':'步行','maps_direction_bicycling':'骑行'}.get(tool_name,'路线规划')
                    error_msg = f'缺少出发/目的地坐标，请先通过地理查询或详情获取坐标后再规划{label}路线'
                    result = {"success": False, "error": error_msg, "error_type": "MISSING_COORDINATES"}
                    payload = json.dumps(result, ensure_ascii=False)
                    log_entry = {"call": f"{server_name}.{tool_name}", "args": tool_args, "result": payload, "metrics": {"tool": tool_name, "server": server_name, "success": False, "error_type": "MISSING_COORDINATES"}}
                    from langchain_core.messages import ToolMessage as _TM
                    return log_entry, _TM(content=payload, tool_call_id=tool_id, name=tool_name_full)

                # 跨城距离阈值守卫（配置驱动）
                cfg = getattr(self, 'prefetch_cfg', {}) or {}
                dcfg = (cfg.get('direction') or {})
                guard = (dcfg.get('cross_city_guard') or {})
                enabled = bool(guard.get('enabled', True))
                modes = guard.get('modes') if isinstance(guard.get('modes'), list) else ['driving','walking','bicycling','transit']
                mode_enabled = guard.get('mode_enabled') if isinstance(guard.get('mode_enabled'), dict) else {'driving': True, 'walking': True, 'bicycling': True, 'transit': True}
                # 将工具名映射为模式名
                mode = 'driving' if tool_name == 'maps_direction_driving' else ('walking' if tool_name == 'maps_direction_walking' else ('bicycling' if tool_name == 'maps_direction_bicycling' else ('transit' if tool_name == 'maps_direction_transit_integrated' else 'driving')))
                if enabled and mode in modes and bool(mode_enabled.get(mode, True)):
                    def _parse_lnglat(s):
                        a,b = s.split(',',1)
                        return float(a.strip()), float(b.strip())
                    try:
                        o_lng, o_lat = _parse_lnglat(tool_args.get('origin'))
                        d_lng, d_lat = _parse_lnglat(tool_args.get('destination'))
                        from math import radians, sin, cos, asin, sqrt
                        R = 6371.0
                        dlat = radians(d_lat - o_lat)
                        dlon = radians(d_lng - o_lng)
                        a = sin(dlat/2)**2 + cos(radians(o_lat)) * cos(radians(d_lat)) * sin(dlon/2)**2
                        c = 2 * asin(sqrt(a))
                        dist_km = R * c
                    except Exception:
                        dist_km = None
                    # 阈值选择优先级：per_mode[mode] > default_max_km > max_distance_km(兼容旧配置) > 80
                    per_mode = guard.get('per_mode') if isinstance(guard.get('per_mode'), dict) else {}
                    default_max = guard.get('default_max_km')
                    sel = per_mode.get(mode) if mode in per_mode else (default_max if default_max is not None else guard.get('max_distance_km'))
                    try:
                        max_km = float(sel if sel is not None else 80)
                    except Exception:
                        max_km = 80.0
                    if isinstance(dist_km, (int, float)) and dist_km > max_km:
                        label = {'driving':'驾车','walking':'步行','bicycling':'骑行','transit':'公交/地铁'}.get(mode, '路线')
                        msg = f'{label}距离约{dist_km:.1f}km，超过阈值{max_km:.0f}km。请改用跨城交通或确认是否需要长距离{label}规划。'
                        result = {"success": False, "error": msg, "error_type": "CROSS_CITY_DISTANCE_BLOCKED", "distance_km": round(dist_km,1)}
                        if mode == 'transit' and isinstance(self.session_context, dict):
                            try:
                                def _lookup_city_by_location(loc: Optional[str]) -> Optional[str]:
                                    if not isinstance(loc, str):
                                        return None
                                    cache = self.session_context.get('geo_cache')
                                    if not isinstance(cache, dict):
                                        return None
                                    for entry in cache.values():
                                        if isinstance(entry, dict) and entry.get('location') == loc:
                                            candidate = entry.get('city') or entry.get('alias') or entry.get('name')
                                            normalized = self._normalize_city_value(candidate)
                                            if normalized:
                                                return normalized
                                    return None

                                origin_city = self._normalize_city_value(tool_args.get('city')) if tool_args.get('city') else None
                                dest_city = self._normalize_city_value(tool_args.get('cityd')) if tool_args.get('cityd') else None
                                if not origin_city:
                                    origin_city = _lookup_city_by_location(tool_args.get('origin')) or origin_city
                                if not dest_city:
                                    dest_city = _lookup_city_by_location(tool_args.get('destination')) or dest_city
                                origin_city = origin_city or "起点"
                                dest_city = dest_city or "终点"
                                note = f"跨城市公交规划已跳过：{origin_city} → {dest_city}（约{dist_km:.1f}km 超过阈值{max_km:.0f}km）"
                                notes = self.session_context.setdefault('transit_notes', [])
                                if isinstance(notes, list) and note not in notes:
                                    notes.append(note)
                            except Exception:
                                pass
                        payload = json.dumps(result, ensure_ascii=False)
                        log_entry = {"call": f"{server_name}.{tool_name}", "args": tool_args, "result": payload, "metrics": {"tool": tool_name, "server": server_name, "success": False, "error_type": "CROSS_CITY_DISTANCE_BLOCKED"}}
                        from langchain_core.messages import ToolMessage as _TM
                        return log_entry, _TM(content=payload, tool_call_id=tool_id, name=tool_name_full)
        except Exception:
            pass

                # 已移除城市纠偏逻辑，避免地域特化；保留原始 LLM 参数


        if self.tool_runtime.is_disabled(tool_name_full):
            result = {
                "success": False,
                "error": "当前工具已被禁用，请选择其他方式。",
                "error_type": "DISABLED_TOOL",
            }
            payload = json.dumps(result, ensure_ascii=False)
            log_entry["result"] = payload
            log_entry["metrics"] = {
                "tool": tool_name_full,
                "server": server_name,
                "success": False,
                "error_type": "DISABLED_TOOL",
                "response_time": None,
                "timestamp": None,
            }
            return log_entry, ToolMessage(content=payload, tool_call_id=tool_id, name=tool_name_full)

        signature = self._create_tool_signature(tool_name_full, tool_args)
        cached_entry = self.runtime_tool_cache.get(signature)
        if cached_entry:
            cached_metrics = dict(cached_entry["metrics"])
            cached_metrics["from_cache"] = True
            log_entry["result"] = cached_entry["payload"]
            log_entry["metrics"] = cached_metrics
            return log_entry, ToolMessage(content=cached_entry["payload"], tool_call_id=tool_id, name=tool_name_full)

        log_entry["call"] = f"{server_name}.{tool_name}"

        try:
            result = await self._call_tool_with_limiter(
                server_name,
                tool_name,
                tool_args,
                label=tool_name_full,
            )
        except asyncio.TimeoutError:
            timeout_hint = self._timeout_hint("tool")
            timeout_payload = {
                "success": False,
                "error": f"工具调用超时（{timeout_hint}）",
                "error_type": "TIMEOUT",
            }
            result_content = json.dumps(timeout_payload, ensure_ascii=False)
            log_entry["result"] = result_content
            log_entry["metrics"] = {
                "tool": tool_name_full,
                "server": server_name,
                "success": False,
                "error_type": "TIMEOUT",
                "response_time": None,
                "timestamp": None,
            }
            return log_entry, ToolMessage(content=result_content, tool_call_id=tool_id, name=tool_name_full)

        result = await self.tool_runtime.post_process(
            tool_name_full,
            tool_args,
            result,
            self.session_context,
            plan_metadata,
        )

        metrics = {
            "tool": tool_name_full,
            "server": server_name,
            "success": bool(result.get("success")),
            "error_type": result.get("error_type"),
            "response_time": result.get("response_time"),
            "timestamp": result.get("timestamp"),
        }
        if result.get("intelligent_fallback"):
            metrics["fallback_used"] = True
            metrics["fallback_reason"] = result.get("fallback_reason")

        result_content = json.dumps(result, ensure_ascii=False)
        log_entry["result"] = result_content
        log_entry["metrics"] = metrics
        self.runtime_tool_cache[signature] = {
            "result": result,
            "payload": result_content,
            "metrics": metrics,
        }
        return log_entry, ToolMessage(content=result_content, tool_call_id=tool_id, name=tool_name_full)

    def _lookup_plan_metadata(self, tool_name: Optional[str], args: Dict[str, Any], plan_snapshot: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not tool_name or "__" not in tool_name:
            return None
        signature = self._create_tool_signature(tool_name, args)
        for item in plan_snapshot or []:
            if not isinstance(item, dict):
                continue
            plan_tool = item.get('tool')
            plan_args = item.get('args', {}) or {}
            if plan_tool and signature == self._create_tool_signature(plan_tool, plan_args):
                metadata = item.get('metadata')
                return dict(metadata) if isinstance(metadata, dict) else None
        return None

    async def _execute_with_parallel_verification(self, server_name: str, tool_name: str, tool_args: Dict[str, Any]) -> List[Dict]:
        """执行并行验证：对某些工具自动并行调用相关验证工具"""
        
                
        # 定义并行验证规则（完全通用，基于工具特性而非具体内容）
        parallel_strategies = {
            # 高德地图：地理编码 <-> 文本搜索 互相验证
            ("amap", "maps_geo"): [
                ("amap", "maps_text_search", self._convert_geo_to_text_args),
            ],
            ("amap", "maps_text_search"): [
                ("amap", "maps_geo", self._convert_text_to_geo_args),
            ],
        }
        
        results = []
        execution_log = []  # 收集执行日志
        
        # 执行主要工具调用
        execution_log.append(f"🔍 执行主查询: {server_name}.{tool_name}")
        try:
            primary_result = await self._call_tool_with_limiter(server_name, tool_name, tool_args, label=f"{server_name}__{tool_name}")
        except asyncio.TimeoutError:
            timeout_hint = self._timeout_hint("tool")
            primary_result = {
                "success": False,
                "error": f"工具调用超时（{timeout_hint}）",
                "error_type": "TIMEOUT",
            }
        results.append({
            "server": server_name,
            "tool": tool_name,
            "args": tool_args,
            "result": primary_result,
            "type": "primary"
        })
        
        # 记录主查询结果
        if primary_result.get("success"):
            execution_log.append(f"  ✅ 主查询成功")
        else:
            execution_log.append(f"  ❌ 主查询失败: {primary_result.get('error', 'Unknown error')}")
        
        # 检查是否有并行验证策略
        strategy_key = (server_name, tool_name)
        if strategy_key in parallel_strategies:
            execution_log.append(f"🔄 启动并行验证机制")
            for verify_server, verify_tool, args_converter in parallel_strategies[strategy_key]:
                try:
                    # 转换参数
                    verify_args = args_converter(tool_args)
                    if verify_args:  # 只有能成功转换参数才执行
                        execution_log.append(f"🔍 并行验证查询: {verify_server}.{verify_tool}")
                        try:
                            verification_result = await self._call_tool_with_limiter(
                                verify_server,
                                verify_tool,
                                verify_args,
                                label=f"{verify_server}__{verify_tool}",
                            )
                        except asyncio.TimeoutError:
                            timeout_hint = self._timeout_hint("tool")
                            verification_result = {
                                "success": False,
                                "error": f"工具调用超时（{timeout_hint}）",
                                "error_type": "TIMEOUT",
                            }
                        results.append({
                            "server": verify_server,
                            "tool": verify_tool,
                            "args": verify_args,
                            "result": verification_result,
                            "type": "verification"
                        })
                        
                        # 记录验证查询结果
                        if verification_result.get("success"):
                            execution_log.append(f"  ✅ 验证查询成功")
                        else:
                            execution_log.append(f"  ❌ 验证查询失败: {verification_result.get('error', 'Unknown error')}")
                    else:
                        execution_log.append(f"  ⚠️  参数转换失败，跳过验证查询: {verify_server}.{verify_tool}")
                except Exception as e:
                    execution_log.append(f"  ❌ 验证查询异常: {verify_server}.{verify_tool} - {str(e)}")
        else:
            execution_log.append(f"ℹ️  无并行验证策略")
        
        # 将执行日志添加到所有结果中，供后续整合时使用
        for result in results:
            result["execution_log"] = execution_log.copy()

        
        return results
    
    def _convert_geo_to_text_args(self, geo_args: Dict[str, Any]) -> Dict[str, Any]:
        """将地理编码参数转换为文本搜索参数"""
        address = geo_args.get("address")
        if not address:
            return None
        
        text_args = {
            "keywords": address,
            "citylimit": False  # 默认不限制城市，让文本搜索发挥智能优势
        }
        
        # 如果原查询有城市参数，也传递给文本搜索
        if "city" in geo_args and geo_args["city"]:
            text_args["city"] = geo_args["city"]
            text_args["citylimit"] = True
        
        return text_args
    
    def _convert_text_to_geo_args(self, text_args: Dict[str, Any]) -> Dict[str, Any]:
        """将文本搜索参数转换为地理编码参数"""
        keywords = text_args.get("keywords")
        if not keywords:
            return None
        
        geo_args = {
            "address": keywords
        }
        
        # 如果文本搜索有城市参数，也传递给地理编码
        if "city" in text_args and text_args["city"]:
            geo_args["city"] = text_args["city"]
        
        return geo_args
    
    def _integrate_parallel_results(self, results: List[Dict], original_args: Dict) -> Dict:
        """整合并行查询结果，供LLM智能选择"""
        
                
        overall_success = any(
            isinstance(result_info.get("result"), dict) and result_info["result"].get("success")
            for result_info in results
        )
        integrated = {
            "success": overall_success,
            "parallel_verification": True,
            "query_info": {
                "original_args": original_args,
                "total_methods": len(results),
                "verification_note": "系统已使用多种查询方法获取结果，请根据结果质量和相关性选择最合适的信息。"
            },
            "results": {}
        }
        
        # 添加执行日志到结果开头
        if results and "execution_log" in results[0]:
            execution_log = results[0]["execution_log"]
            integrated["execution_summary"] = {
                "title": "🔍 并行验证执行过程",
                "process": execution_log,
                "summary": f"共执行了 {len(results)} 个查询方法，包含 {len([r for r in results if r['type'] == 'primary'])} 个主查询和 {len([r for r in results if r['type'] == 'verification'])} 个验证查询"
            }
        
        # 整理各个工具的结果
        for result_info in results:
            tool_key = f"{result_info['server']}.{result_info['tool']}"
            
            integrated["results"][tool_key] = {
                "method": result_info["tool"],
                "type": result_info["type"],
                "success": result_info["result"].get("success", False),
                "data": result_info["result"].get("result"),
                "error": result_info["result"].get("error"),
                "args_used": result_info["args"]
            }
            
            if not result_info["result"].get("success"):
                integrated["results"][tool_key]["error_type"] = result_info["result"].get("error_type")
        
        # 添加智能选择指导
        integrated["selection_guidance"] = {
            "instruction": "系统已通过多种方法查询相同信息，请智能选择最佳结果。选择标准：",
            "criteria": [
                "1. 相关性：结果与查询内容的匹配程度",
                "2. 准确性：地理位置和信息的合理性",
                "3. 完整性：提供信息的详细程度", 
                "4. 可信度：不同方法结果的一致性"
            ],
            "decision_process": [
                "比较各方法的结果质量和可信度",
                "如果地理编码和文本搜索结果不一致，优先考虑文本搜索的语义理解优势",
                "合并互补信息，提供最全面准确的答案",
                "明确说明选择理由和信息来源"
            ]
        }

        
        return integrated

    async def executor_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        queue = config.get('configurable', {}).get('update_queue')
        last_message = state['messages'][-1]
        tool_calls = self._get_tool_calls_from_message(last_message)
        if not tool_calls:
            return {'messages': [], 'telemetry': state.get('telemetry', {}), 'plan': state.get('plan', []), 'pending_tool_hints': state.get('pending_tool_hints', []), 'last_cycle_had_tools': False}
        plan_snapshot = list(state.get('plan', []))
        analysis_snapshot = state.get('analysis') if isinstance(state.get('analysis'), dict) else (state.get('analysis') or {})
        action_descriptions = self._summarize_tool_batch(tool_calls, plan_snapshot, analysis_snapshot)
        action_summary = '；'.join(action_descriptions) if action_descriptions else f"启动 {len(tool_calls)} 项任务"
        critic_context = state.get('plan_critic_context') if isinstance(state.get('plan_critic_context'), dict) else {}
        detail_payload: Dict[str, Any] = {
            "planned": len(tool_calls),
            "next_step": "等待任务完成",
        }
        critic_sig = None
        if critic_context:
            critic_snapshot = {
                "max_parallel": critic_context.get("max_parallel"),
                "promoted": critic_context.get("promoted"),
                "deferred": critic_context.get("deferred"),
                "notes": critic_context.get("notes"),
            }
            detail_payload["plan_critic"] = critic_snapshot
            try:
                critic_sig = json.dumps(critic_snapshot, sort_keys=True, ensure_ascii=False)
            except Exception:
                critic_sig = None
        await self._record_progress_event(
            state,
            "tool_execution",
            action_summary,
            status="in_progress",
            detail=detail_payload,
            queue=queue,
        )
        if critic_sig and critic_sig != self._last_executor_critic_sig:
            summary_bits: List[str] = []
            mp = critic_context.get('max_parallel')
            if isinstance(mp, int):
                summary_bits.append(f"并行上限 {mp}")
            promoted = critic_context.get('promoted') or []
            if promoted:
                summary_bits.append("提升 " + ", ".join(promoted))
            deferred = critic_context.get('deferred') or []
            if deferred:
                summary_bits.append("延后 " + ", ".join(deferred))
            if summary_bits:
                await self._log_update('log', "  -> [执行器] 计划审校上下文: " + "；".join(summary_bits), queue)
            self._last_executor_critic_sig = critic_sig
        await self._log_update('progress', f"⏳ 正在并行调用 {len(tool_calls)} 个工具...", queue)
        if queue:
            await asyncio.sleep(0.1)
        # DAG就绪性检查：当计划项存在 metadata.depends_on（依赖项）时，仅允许“依赖已完成”的调用进入本批次
        def _deps_satisfied(item: Optional[Dict[str, Any]], snapshot: List[Dict[str, Any]]) -> tuple[bool, list[str]]:
            if not isinstance(item, dict):
                return True, []
            md = item.get('metadata') or {}
            depends = md.get('depends_on')
            if not depends:
                return True, []
            if not isinstance(depends, (list, tuple)):
                depends = [depends]
            missing: list[str] = []
            for dep in depends:
                # 支持三种形式：字符串tool名、完整签名、对象{tool,args}
                dep_tool = None; dep_args = None; dep_sig = None
                if isinstance(dep, str):
                    if '|' in dep:
                        dep_sig = dep
                    else:
                        dep_tool = dep
                elif isinstance(dep, dict):
                    dep_tool = dep.get('tool')
                    dep_args = dep.get('args') if isinstance(dep.get('args'), dict) else None
                # 遍历快照判断是否存在“已完成”的依赖
                ok = False
                for it in snapshot:
                    if not isinstance(it, dict):
                        continue
                    if it.get('status') != self.plan_manager.STATUS_SUCCEEDED:
                        continue
                    if dep_sig:
                        # 粗放签名匹配：工具名一致且参数为子集
                        tool, _, payload = dep_sig.partition('|')
                        if tool and it.get('tool') == tool:
                            try:
                                import json as _json
                                exp = _json.loads(payload) if payload else {}
                            except Exception:
                                exp = {}
                            if self._args_subset(exp, it.get('args') or {}):
                                ok = True; break
                    else:
                        if dep_tool and it.get('tool') != dep_tool:
                            continue
                        if dep_args is not None and not self._args_subset(dep_args, it.get('args') or {}):
                            continue
                        ok = True; break
                if not ok:
                    label = dep_sig or (dep_tool or 'unknown')
                    missing.append(str(label))
            return (len(missing) == 0), missing
        deduped_calls = []
        seen_signatures = set()
        binder_logs: List[str] = []
        alignment_by_sig: Dict[str, Dict[str, Any]] = {}
        state_session_ctx = state.get('session_ctx') if isinstance(state.get('session_ctx'), dict) else self.session_context
        used_plan_signatures: Set[str] = set()
        for tc in tool_calls:
            if isinstance(tc, dict):
                name = tc.get('name')
                args = tc.get('args', {})
            else:
                name = getattr(tc, 'name', None)
                args = getattr(tc, 'args', None) or {}
            plan_item, match_score = self._match_plan_item(name, plan_snapshot, args)
            alignment_note = self._enforce_plan_alignment(name, plan_item, args, analysis_snapshot, match_score)
            if alignment_note:
                binder_logs.append(alignment_note)
            plan_signature = None
            if plan_item is None and name and plan_snapshot:
                fallback_item = self._fallback_plan_match(name, plan_snapshot, used_plan_signatures)
                if fallback_item:
                    plan_item, plan_signature = fallback_item
                    match_score = 0.0
            if plan_item is not None and plan_signature is None:
                plan_signature = self._create_tool_signature(plan_item.get('tool'), plan_item.get('args') or {})
                used_plan_signatures.add(plan_signature)
            if plan_item is not None:
                # 依赖未满足则跳过本轮调用，避免“先详情后搜索”等错误顺序
                ready, missing = _deps_satisfied(plan_item, plan_snapshot)
                if not ready:
                    skip_msg = f"  -> 跳过: {name or 'unknown'} 依赖未满足 -> {', '.join(missing)}"
                    await self._log_update('log', skip_msg, queue)
                    continue
            original_args = dict(args) if isinstance(args, dict) else {}
            if isinstance(args, dict) and plan_item is not None:
                state_payload = dict(state) if isinstance(state, dict) else {}
                if 'session_ctx' not in state_payload:
                    state_payload['session_ctx'] = state_session_ctx
                slot_key = (plan_item or {}).get('metadata', {}).get('slot_key') if isinstance(plan_item, dict) else None
                if slot_key:
                    state_payload['binder_slot_key'] = slot_key
                    state_payload['binder_slot_city_key'] = f"{slot_key}_city"
                if name == 'amap__maps_geo':
                    desired_city = None
                    if isinstance(analysis_snapshot, dict):
                        slots_ctx = analysis_snapshot.get('slots', {}) if isinstance(analysis_snapshot.get('slots'), dict) else {}
                        if slot_key:
                            desired_city = slots_ctx.get(f'{slot_key}_city')
                            if not desired_city:
                                desired_city = slots_ctx.get(f'{slot_key}_province')
                        if not desired_city and slot_key:
                            geo_cache = {}
                            if isinstance(state_session_ctx, dict):
                                geo_cache = state_session_ctx.get('geo_cache') or {}
                            if isinstance(geo_cache, dict):
                                slot_geo = geo_cache.get(slot_key)
                                if isinstance(slot_geo, dict):
                                    desired_city = slot_geo.get('city')
                        if not desired_city and slot_key in ('origin', 'destination'):
                            desired_city = slots_ctx.get(f'{slot_key}_city')
                    desired_city_norm = self.tool_runtime.normalize_city_value(desired_city)
                    current_city_norm = self.tool_runtime.normalize_city_value(args.get('city'))
                    if desired_city_norm and not current_city_norm:
                        args['city'] = desired_city_norm
                        binder_logs.append(f"  -> 参数校正: {name.replace('__', '.')} => city={desired_city_norm}")
                changed = self.argument_binder.bind(
                    name,
                    args,
                    plan_item=plan_item,
                    analysis=analysis_snapshot,
                    state=state_payload,
                )
                if changed:
                    updates = [f"{k}={args.get(k)}" for k, v in args.items() if original_args.get(k) != v]
                    if updates:
                        binder_logs.append(f"  -> 参数补全: {name.replace('__', '.')} => {', '.join(updates)}")
                if not isinstance(tc, dict) and hasattr(tc, 'args'):
                    setattr(tc, 'args', args)
            signature = self._create_tool_signature(name, args) if name else None
            if signature and signature in seen_signatures:
                continue
            if name and self.tool_runtime.should_skip_tool(name, args):
                continue
            if signature:
                seen_signatures.add(signature)
                alignment_by_sig[signature] = {
                    'plan_item': plan_item,
                    'match_score': match_score,
                }
            deduped_calls.append(tc)
        # 控制并发上限，按服务分组并行执行
        max_n = getattr(self, "max_parallel_tools", None)
        grouped_calls = self._group_tool_calls_by_server(deduped_calls)
        group_specs = []
        for server_name, calls in grouped_calls.items():
            group_specs.append((server_name, calls, self._execute_tool_group(calls, plan_snapshot, max_n)))
        results: List[tuple[Dict, ToolMessage]] = []
        if group_specs:
            try:
                group_results = await asyncio.gather(*(spec[2] for spec in group_specs))
            except BaseException as exc:
                for server_name, calls, _ in group_specs:
                    preview = calls[:3]
                    await self._log_update('log', f"  -> 异常调用详情[{server_name}]: {preview}", queue)
                    await self._log_update('log', f"  -> 并行执行异常: {exc!r} | 服务: {server_name} | 调用数: {len(calls)}", queue)
                await self._log_update('log', traceback.format_exc(), queue)
                raise
            for outcome in group_results:
                if outcome:
                    results.extend(outcome)
        else:
            results = []

        log_lines = ['\n--- 🛠️  [并行执行节点] ---']
        log_lines.extend(binder_logs)
        # 执行结果：构建签名->payload/metrics映射，保证每个tool_call_id都有对应的ToolMessage
        executed_by_sig = {}
        telemetry_state = dict(state.get('telemetry', {}))
        invocations = list(telemetry_state.get('tool_invocations', []))
        success_count = 0
        failure_count = 0
        for log_entry, tool_message in results:
            try:
                full_name = getattr(tool_message, 'name', None) or log_entry.get('call', '').replace('.', '__')
                signature = self._create_tool_signature(full_name, log_entry.get('args', {}) or {})
                executed_by_sig[signature] = {
                    'payload': log_entry.get('result'),
                    'metrics': log_entry.get('metrics'),
                    'name': full_name,
                    'plan_item': alignment_by_sig.get(signature, {}).get('plan_item'),
                }
            except Exception:
                pass
            log_lines.append(f"  -> 调用: {log_entry['call']}")
            try:
                args_preview = {k: v for k, v in (log_entry.get('args') or {}).items() if k in ('address','keywords','origin','destination','city','cityd','date','fromStation','toStation')}
            except Exception:
                args_preview = log_entry.get('args')
            log_lines.append(f"     参数: {args_preview}")
            raw_payload = log_entry.get('result')
            if isinstance(raw_payload, str):
                try:
                    payload = json.loads(raw_payload)
                except Exception:
                    payload = {}
            else:
                payload = raw_payload or {}
            success = payload.get('success')
            signature = self._create_tool_signature(full_name, log_entry.get('args', {}) or {}) if full_name else None
            plan_item = alignment_by_sig.get(signature, {}).get('plan_item') if signature else None
            err_t = payload.get('error_type')
            rt = payload.get('response_time')
            fb = ''
            if payload.get('fallback_used'):
                src = payload.get('fallback_source') or '-'
                rsn = payload.get('fallback_reason') or '-'
                fb = f"; 回退: {src}({rsn})"
            rt_s = f"{rt:.3f}s" if isinstance(rt,(int,float)) else '-'
            status = '成功' if success else ('失败' if success is False else '未知')
            log_lines.append(f"  <- 结果: {status}; 用时 {rt_s}; 错误: {err_t or '-'}{fb}")
            if success:
                success_count += 1
            elif success is False:
                failure_count += 1
            metrics = log_entry.get('metrics')
            # 关键要点提炼（按工具类型提取核心字段）
            try:
                call_name = log_entry.get("call")
                res = payload.get("result") if isinstance(payload, dict) else None
                if call_name == "12306.get-current-date" and isinstance(res, str):
                    log_lines.append("  ↳ 日期: " + res)
                elif call_name in ("12306.get-station-code-of-citys","12306.get-station-code-by-names","12306.get-stations-code-in-city") and isinstance(res, dict):
                    pairs=[]
                    for k,v in res.items():
                        if isinstance(v, dict):
                            code=v.get("station_code") or v.get("code")
                            name=v.get("station_name") or v.get("station") or k
                            if code:
                                pairs.append(name + "->" + code)
                    if pairs:
                        log_lines.append("  ↳ 站点: " + " | ".join(pairs[:4]))
                elif call_name == "12306.get-tickets" and isinstance(res, str):
                    lines=[ln.strip() for ln in res.splitlines() if "->" in ln][:2]
                    if lines:
                        log_lines.append("  ↳ 车次: " + " / ".join(lines))
                elif call_name == "amap.maps_geo" and isinstance(res, dict):
                    arr=res.get("results")
                    if isinstance(arr,list) and arr:
                        it=arr[0]
                        loc=str(it.get("location"))
                        city=str(it.get("city") or "")
                        dist=str(it.get("district") or "")
                        ad=str(it.get("adcode") or "")
                        city_show = city + ("·"+dist if dist else "")
                        log_lines.append("  ↳ 位置: " + loc + "; 城市: " + city_show + "; adcode: " + ad)
                elif call_name == "amap.maps_search_detail" and isinstance(res, dict):
                    nm=str(res.get("name") or "")
                    rating=str(res.get("rating") or "")
                    loc=str(res.get("location") or "")
                    t = str(res.get("type") or "")
                    label = "酒店" if ("酒店" in t or "宾馆" in t or "民宿" in t) else "地点"
                    log_lines.append("  ↳ " + label + ": " + nm + " | 评分:" + (rating or "-") + " | 位置:" + loc)
                elif call_name == "amap.maps_around_search" and isinstance(res, dict):
                    pois=res.get("pois")
                    if isinstance(pois,list) and pois:
                        names=[(p.get("name") or "") + "(" + (p.get("id") or "") + ")" for p in pois[:3]]
                        log_lines.append("  ↳ 附近: " + "，".join(names))
                elif call_name == "amap.maps_direction_driving" and isinstance(res, dict):
                    paths=(res.get("paths") or [])
                    if paths:
                        d=paths[0].get("distance"); t=paths[0].get("duration")
                        try:
                            km = (str(round(float(d)/1000,1)) + "km") if d is not None else "-"
                        except Exception:
                            km = str(d) if d is not None else "-"
                        try:
                            mins = int(int(t)/60) if t is not None else None
                            tm = (str(mins) + "分钟") if mins is not None else "-"
                        except Exception:
                            tm = str(t) if t is not None else "-"
                        log_lines.append("  ↳ 驾车: 距离" + km + " 用时" + tm)
                elif call_name == "amap.maps_direction_transit_integrated" and isinstance(res, dict):
                    dist=str(res.get("distance") or "-")
                    dur=str(res.get("duration") or "-")
                    log_lines.append("  ↳ 公交: 距离" + dist + " 用时" + dur)
                elif call_name == "amap.maps_weather" and isinstance(res, dict):
                    city=str(res.get("city") or "")
                    f=None
                    arr=res.get("forecasts")
                    if isinstance(arr,list) and arr:
                        f=arr[0]
                    if isinstance(f,dict):
                        info = city + " " + str(f.get("date","")) + " " + str(f.get("dayweather","")) + " " + str(f.get("daytemp","")) + "°C/" + str(f.get("nighttemp","")) + "°C"
                        log_lines.append("  ↳ 天气: " + info)
            except Exception:
                pass
            if metrics:
                invocations.append(metrics)
        # 使用原始tool_calls顺序，为每个id生成对应的ToolMessage；重复调用复用相同payload
        tool_messages: List[ToolMessage] = []
        for tc in tool_calls:
            if isinstance(tc, dict):
                t_name = tc.get('name'); t_args = tc.get('args', {}) or {}; t_id = tc.get('id')
            else:
                t_name = getattr(tc, 'name', None); t_args = getattr(tc, 'args', None) or {}; t_id = getattr(tc, 'id', None)
            sig = self._create_tool_signature(t_name, t_args) if t_name else None
            payload = None
            if sig and sig in executed_by_sig:
                payload = executed_by_sig[sig]['payload']
            # Fallback 1: try signature without optional 'city' for geo/text search
            if payload is None and isinstance(t_args, dict) and t_name in ('amap__maps_geo','amap__maps_text_search'):
                alt_args = dict(t_args); alt_args.pop('city', None)
                alt_sig = self._create_tool_signature(t_name, alt_args)
                if alt_sig in executed_by_sig:
                    payload = executed_by_sig[alt_sig]['payload']
            # Fallback 2: reuse any payload executed with the same tool name
            if payload is None and t_name:
                for k,v in executed_by_sig.items():
                    if v.get('name') == t_name:
                        payload = v.get('payload'); break
            if payload is None:
                payload = json.dumps({'success': False, 'error': 'DUPLICATE_CALL_REPLAY_MISSING', 'error_type': 'REPLAY_ERROR'}, ensure_ascii=False)
            tool_messages.append(ToolMessage(content=payload, tool_call_id=t_id, name=t_name or 'unknown'))
        telemetry_state['tool_invocations'] = invocations[-200:]
        await self._log_update('log', '\n'.join(log_lines), queue)
        completion_summary = action_summary
        notes = None
        if failure_count and success_count == 0:
            notes = "请检查参数或稍后重试"
        await self._record_progress_event(
            state,
            "tool_execution",
            completion_summary,
            status="completed",
            detail={
                "total": len(results),
                "success": success_count,
                "failed": failure_count,
                "next_step": "进行结果校验",
                **({"notes": notes} if notes else {}),
            },
            queue=queue,
        )
        should_batch, pattern, batch_data = self.batch_enhancer.should_enable_batch_processing(tool_messages)
        plan_updates: List[Dict[str, Any]] = []
        new_hints: List[str] = []
        if should_batch and pattern:
            known_detail_ids = self._collect_known_detail_ids(state.get('plan', []), state_session_ctx)
            detail_cfg = None
            try:
                prefetch_cfg = getattr(self, 'prefetch_cfg', {}) or {}
                if isinstance(prefetch_cfg, dict):
                    detail_cfg = prefetch_cfg.get('detail')
            except Exception:
                detail_cfg = None
            try:
                configured_limit = int((detail_cfg or {}).get('top_n', pattern.max_batch_size) or pattern.max_batch_size)
            except Exception:
                configured_limit = pattern.max_batch_size
            detail_limit = max(1, min(pattern.max_batch_size, configured_limit))
            existing_details = self._count_pending_details(state.get('plan', []))
            generated_calls = self.batch_enhancer.generate_batch_tool_calls(pattern, batch_data, user_query=self.last_query)
            if generated_calls:
                normalized: List[Tuple[Optional[str], Dict[str, Any]]] = []
                for call in generated_calls:
                    call_name = getattr(call, 'name', None)
                    call_args = getattr(call, 'args', None)
                    if call_name is None and isinstance(call, dict):
                        call_name = call.get('name')
                    if call_args is None:
                        call_args = call.get('args', {}) if isinstance(call, dict) else {}
                    if not isinstance(call_args, dict):
                        call_args = {}
                    if existing_details + len(normalized) >= detail_limit:
                        break
                    identifier_value = call_args.get(pattern.identifier_field)
                    if identifier_value is not None:
                        identifier_key = str(identifier_value)
                        if identifier_key in known_detail_ids:
                            continue
                        known_detail_ids.add(identifier_key)
                    normalized.append((call_name or pattern.detail_tool, call_args))
                if normalized:
                    for resolved_name, call_args in normalized:
                        plan_updates.append({
                            'tool': resolved_name,
                            'args': call_args,
                            'priority': 3.5,
                            'metadata': {'source': 'batch_enhancer', 'suppress_hint': False, 'required': True},
                        })
                    readable = ', '.join(str(args.get(pattern.identifier_field, '')) for _, args in normalized)
                    new_hints.append(f"批量建议：一次性查询 {pattern.detail_tool} 以获取 [{readable}] 的详细信息。")
        analysis = state.get('analysis') or {}
        category = analysis.get('category') if isinstance(analysis, dict) else None
        if plan_updates and category:
            plan_updates = self._apply_strategy_bias(plan_updates, category)
        merged_plan = self.plan_manager.merge_plan(state.get('plan', []), plan_updates)
        completed_signatures = self.tool_runtime.consume_completed_signatures()
        merged_plan = self.plan_manager.mark_results(merged_plan, tool_calls, tool_messages, completed_signatures)
        merged_plan = self._prune_plan_with_context(merged_plan)
        retained_plan: List[Dict[str, Any]] = []
        fallback_updates: List[Dict[str, Any]] = []
        for plan_item in merged_plan:
            if plan_item.get('tool') == 'amap__maps_geo' and plan_item.get('status') == self.plan_manager.STATUS_FAILED:
                metadata = plan_item.setdefault('metadata', {})
                if metadata.get('fallback_added'):
                    continue
                fallback_args = self._convert_geo_to_text_args(plan_item.get('args', {}))
                if not fallback_args:
                    retained_plan.append(plan_item)
                    continue
                metadata['fallback_added'] = True
                fallback_updates.append({
                    'tool': 'amap__maps_text_search',
                    'args': fallback_args,
                    'priority': plan_item.get('priority', 3.0),
                    'metadata': {
                        'source': 'geo_fallback',
                        'origin_tool': 'amap__maps_geo',
                        'slot_key': metadata.get('slot_key'),
                    },
                })
                hint_msg = 'geo失败：已改用 amap.maps_text_search 处理相同地址。'
                if hint_msg not in new_hints:
                    new_hints.append(hint_msg)
            else:
                retained_plan.append(plan_item)
        merged_plan = retained_plan
        if fallback_updates:
            if category:
                fallback_updates = self._apply_strategy_bias(fallback_updates, category)
            merged_plan = self.plan_manager.merge_plan(merged_plan, fallback_updates)
        # 自动追加 detail：当 geo 失败触发的 text_search 已完成且无坐标时，取 top-1 poi 的 id 追加 detail
        try:
            detail_updates: List[Dict[str, Any]] = []
            # 建立现有 detail 查询集合，避免重复
            existing_detail_ids = set()
            for _it in merged_plan:
                if isinstance(_it, dict) and _it.get('tool') == 'amap__maps_search_detail':
                    _args = _it.get('args') or {}
                    _id = _args.get('id')
                    if _id:
                        existing_detail_ids.add(str(_id))
            for _it in merged_plan:
                if not isinstance(_it, dict):
                    continue
                if _it.get('tool') != 'amap__maps_text_search':
                    continue
                if _it.get('status') != self.plan_manager.STATUS_SUCCEEDED:
                    continue
                t_args = _it.get('args') or {}
                sig = self._create_tool_signature('amap__maps_text_search', t_args)
                payload = None
                try:
                    payload = executed_by_sig.get(sig, {}).get('payload') if isinstance(executed_by_sig, dict) else None
                except Exception:
                    payload = None
                if isinstance(payload, str):
                    try:
                        payload = json.loads(payload)
                    except Exception:
                        payload = {}
                pois = None
                try:
                    if isinstance(payload, dict):
                        _res = payload.get('result') or {}
                        pois = _res.get('pois') if isinstance(_res, dict) else None
                except Exception:
                    pois = None
                if not (isinstance(pois, list) and pois):
                    continue
                top = pois[0] if isinstance(pois[0], dict) else None
                if not top:
                    continue
                # 若 text_search 已返回 location，则无需追加 detail
                if top.get('location'):
                    continue
                poi_id = top.get('id')
                if not poi_id or str(poi_id) in existing_detail_ids:
                    continue
                md = _it.get('metadata') or {}
                detail_updates.append({
                    'tool': 'amap__maps_search_detail',
                    'args': {'id': poi_id},
                    'priority': _it.get('priority', 3.2),
                    'metadata': {
                        'source': 'auto_detail_from_text',
                        'slot_key': md.get('slot_key')
                    }
                })
            if detail_updates:
                if category:
                    detail_updates = self._apply_strategy_bias(detail_updates, category)
                merged_plan = self.plan_manager.merge_plan(merged_plan, detail_updates)
        except Exception:
            pass
        merged_plan = self._prune_plan_with_context(merged_plan)

        subgraph_outputs = dict(state.get('subgraph_outputs') or {})
        cfg = getattr(self, 'prefetch_cfg', {}) or {}
        try:
            domain_plan, domain_session, domain_outputs, domain_logs = await self.domain_runner.run(
                analysis if isinstance(analysis, dict) else {},
                merged_plan,
                state_session_ctx,
                cfg,
            )
        except Exception:
            domain_plan, domain_session, domain_outputs, domain_logs = merged_plan, state_session_ctx, {}, []
        else:
            for line in domain_logs:
                if line:
                    await self._log_update('log', line, queue)
        merged_plan = domain_plan
        state_session_ctx = domain_session
        if isinstance(domain_outputs, dict):
            for key, value in domain_outputs.items():
                if value is not None:
                    subgraph_outputs[key] = value
        merged_plan = self._prune_plan_with_context(merged_plan)
        plan_hints = self.plan_manager.collect_hints(merged_plan)

        pending_hints = []
        for hint in plan_hints + new_hints + list(state.get('pending_tool_hints', [])):
            if hint and hint not in pending_hints:
                pending_hints.append(hint)
        await self._log_plan_overview(queue, merged_plan, "执行后进度")
        if results:
            self.telemetry_recorder.record_execution(invocations[-len(results):])
        conversation_id = self.last_query or (state.get('messages')[0].content if state.get('messages') else 'unknown')
        self.telemetry_recorder.record_plan_state(
            conversation_id,
            'executor',
            self.plan_manager.telemetry_payload(merged_plan),
        )
        if isinstance(state_session_ctx, dict):
            self.session_context = self.session_context_model.bind(state_session_ctx)

        return {
            'messages': tool_messages,
            'telemetry': telemetry_state,
            'plan': merged_plan,
            'pending_tool_hints': pending_hints,
            'last_cycle_had_tools': True,
            'session_ctx': state_session_ctx,
            'subgraph_outputs': subgraph_outputs,
        }





    def _prune_plan_with_context(self, plan: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not plan:
            return []
        station_map = self.session_context.get('station_codes', {}) or {}
        geo_cache = self.session_context.get('geo_cache', {}) or {}
        detail_cache = self.session_context.get('detail_cache', {}) or {}
        detail_limit = None
        try:
            prefetch_cfg = getattr(self, 'prefetch_cfg', {}) or {}
            if isinstance(prefetch_cfg, dict):
                detail_cfg = prefetch_cfg.get('detail') or {}
                if isinstance(detail_cfg, dict):
                    raw_limit = detail_cfg.get('top_n')
                    if raw_limit is not None:
                        detail_limit = max(1, int(raw_limit))
        except Exception:
            detail_limit = None
        # Helper: quick resolvers
        def has_geo_for_address(addr: str) -> bool:
            if not addr:
                return False
            entry = geo_cache.get(addr)
            return isinstance(entry, dict) and bool(entry.get('location'))

        def has_geo_for_slot(slot_key: str) -> bool:
            entry = geo_cache.get(slot_key)
            return isinstance(entry, dict) and bool(entry.get('location'))

        def has_station_for_city(city: str) -> bool:
            return bool(station_map.get(city))

        def has_detail_for_id(detail_id: str) -> bool:
            if not detail_id:
                return False
            return str(detail_id) in detail_cache

        resolved_station_slots = {slot for slot in ('origin', 'destination') if isinstance(station_map.get(slot), str) and station_map.get(slot)}
        resolved_geo_slots = {slot for slot in ('origin', 'destination') if isinstance(geo_cache.get(slot), dict) and geo_cache.get(slot, {}).get('location')}
        pruned: List[Dict[str, Any]] = []
        # Track if any hotel detail已完成，用于裁剪其余detail
        any_detail_succeeded = any(
            (isinstance(item, dict) and item.get('tool') == 'amap__maps_search_detail' and item.get('status') == PLAN_STATUS_COMPLETED)
            for item in (plan or [])
        )
        pending_detail_count = 0
        for item in plan or []:
            try:
                md = (item.get('metadata') or {})
                if md.get('skipped') and md.get('skipped_due_to'):
                    continue
                if md.get('type') == 'hotel_search':
                    q = self.last_query or ''
                    if not re.search('酒店|住宿|宾馆', q):
                        # 移除与酒店无关的搜索步骤
                        continue
            except Exception:
                pass
            tool = item.get('tool')
            metadata = item.get('metadata') or {}
            slot_key = metadata.get('slot_key')
            status = item.get('status')
            if status == PLAN_STATUS_COMPLETED:
                continue
            # 车站编码：若槽位已解析，或根据城市名已缓存编码，则裁剪
            if tool in {'12306__get-stations-code-in-city', '12306__get-station-code-by-names', '12306__get-station-code-of-citys'}:
                if slot_key and slot_key in resolved_station_slots:
                    continue
                args = item.get('args') or {}
                city = args.get('city') or args.get('stationNames') or args.get('citys')
                if isinstance(city, str) and has_station_for_city(city):
                    continue
                if tool in {'12306__get-station-code-by-names', '12306__get-station-code-of-citys'} and resolved_station_slots:
                    continue
            # 地理定位：槽位已解析或地址已在缓存中
            if tool == 'amap__maps_geo':
                if slot_key in resolved_geo_slots:
                    continue
                addr = (item.get('args') or {}).get('address')
                if isinstance(addr, str) and has_geo_for_address(addr):
                    continue
            if tool == 'amap__maps_text_search':
                kw = (item.get('args') or {}).get('keywords')
                if isinstance(kw, str) and has_geo_for_address(kw):
                    continue
            # 酒店详情：已有成功结果或缓存命中时裁剪
            if tool == 'amap__maps_search_detail':
                if any_detail_succeeded:
                    continue
                args = item.get('args') or {}
                detail_id = args.get('id')
                if isinstance(detail_id, str) and has_detail_for_id(detail_id):
                    continue
                if detail_limit is not None and pending_detail_count >= detail_limit:
                    continue
                pending_detail_count += 1
            pruned.append(item)
        return pruned

    def _collect_known_detail_ids(
        self,
        plan: List[Dict[str, Any]] | None,
        session_ctx: Optional[Dict[str, Any]],
    ) -> set[str]:
        known: set[str] = set()
        for item in plan or []:
            if not isinstance(item, dict):
                continue
            if item.get('tool') != 'amap__maps_search_detail':
                continue
            args = item.get('args') or {}
            detail_id = args.get('id')
            if detail_id:
                known.add(str(detail_id))
        if isinstance(session_ctx, dict):
            cache = session_ctx.get('detail_cache')
            if isinstance(cache, dict):
                for key in cache.keys():
                    if key:
                        known.add(str(key))
            history = session_ctx.get('detail_history')
            if isinstance(history, dict):
                for key in history.keys():
                    if key:
                        known.add(str(key))
            elif isinstance(history, (list, set, tuple)):
                for value in history:
                    if value:
                        known.add(str(value))
        return known

    def _count_pending_details(self, plan: List[Dict[str, Any]] | None) -> int:
        if not plan:
            return 0
        count = 0
        for item in plan:
            if not isinstance(item, dict):
                continue
            if item.get('tool') != 'amap__maps_search_detail':
                continue
            if item.get('status') == PLAN_STATUS_COMPLETED:
                continue
            count += 1
        return count

    def _append_transit_notes(self, response: str, session_ctx: Optional[Dict[str, Any]]) -> str:
        notes: List[str] = []
        if isinstance(session_ctx, dict):
            raw_notes = session_ctx.get('transit_notes')
            if isinstance(raw_notes, list):
                for note in raw_notes:
                    if isinstance(note, str):
                        cleaned = note.strip()
                        if cleaned:
                            notes.append(cleaned)
        if not notes:
            return response
        bullet_lines = "\n".join(f"- {note}" for note in notes)
        prefix = "🚧 公交提醒：\n" + bullet_lines
        if response.strip():
            return response.rstrip() + "\n\n" + prefix
        return prefix

    async def _log_stagnation_status(self, state: AgentState, queue: Optional[asyncio.Queue]):
        """专门负责记录停滞状态的日志。"""
        log_lines = []
        stagnation_reason = state.get('stagnation_reason')
        if stagnation_reason:
            log_lines.extend([
                "\n--- 🚦 [循环健康检查] ---",
                f"  -> 决策: 停滞！原因: {stagnation_reason} 流程将强制结束。"
            ])
            if log_lines: await self._log_update('log', '\n'.join(log_lines), queue)
            return

        failures = state.get('consecutive_failures', 0)
        if failures > 0:
             log_lines.extend(["\n--- 🚦 [循环健康检查] ---", f"  -> 决策: 未停滞 (连续失败: {failures})。流程将继续。"])
        if log_lines: await self._log_update('log', '\n'.join(log_lines), queue)


    def _match_plan_item(self, tool_name: Optional[str], plan_snapshot: List[Dict[str, Any]], call_args: Dict[str, Any]) -> tuple[Optional[Dict[str, Any]], float]:
        if not tool_name or not plan_snapshot:
            return None, 0.0
        best_item: Optional[Dict[str, Any]] = None
        best_score = -1.0
        for item in plan_snapshot:
            if not isinstance(item, dict) or item.get('tool') != tool_name:
                continue
            plan_args = item.get('args') if isinstance(item.get('args'), dict) else {}
            score = self._plan_match_score(plan_args, call_args)
            if score > best_score:
                best_score = score
                best_item = item
        if best_score < self.plan_match_threshold:
            return None, max(best_score, 0.0)
        return best_item, best_score

    def _fallback_plan_match(
        self,
        tool_name: Optional[str],
        plan_snapshot: List[Dict[str, Any]],
        used_signatures: Set[str],
    ) -> Optional[tuple[Dict[str, Any], str]]:
        if not tool_name:
            return None
        candidates: List[tuple[float, Dict[str, Any], str]] = []
        for item in plan_snapshot:
            if not isinstance(item, dict) or item.get('tool') != tool_name:
                continue
            if item.get('status') == self.plan_manager.STATUS_SUCCEEDED:
                continue
            plan_args = item.get('args') if isinstance(item.get('args'), dict) else {}
            signature = self._create_tool_signature(tool_name, plan_args)
            if signature in used_signatures:
                continue
            priority = float(item.get('adjusted_priority', item.get('priority', 0.0)) or 0.0)
            candidates.append((priority, item, signature))
        if not candidates:
            return None
        candidates.sort(key=lambda entry: (-entry[0], entry[1].get('metadata', {}).get('type', '')))
        _, chosen_item, signature = candidates[0]
        used_signatures.add(signature)
        return chosen_item, signature

    def _plan_match_score(self, expected: Dict[str, Any], actual: Dict[str, Any]) -> float:
        if not isinstance(expected, dict) or not isinstance(actual, dict):
            return 0.0
        candidate_keys = {k for k, v in expected.items() if v is not None}
        if not candidate_keys:
            return 1.0
        score = 0.0
        total = float(len(candidate_keys))
        for key in candidate_keys:
            exp_val = expected.get(key)
            act_val = actual.get(key)
            if act_val is None:
                continue
            if exp_val == act_val:
                score += 1.0
            elif isinstance(exp_val, str) and isinstance(act_val, str):
                exp_low = exp_val.lower()
                act_low = act_val.lower()
                if exp_low in act_low or act_low in exp_low:
                    score += 0.5
        return score / total if total else 0.0

    def _args_subset(self, expected: Dict[str, Any], actual: Dict[str, Any]) -> bool:
        if not isinstance(expected, dict):
            return False
        if not isinstance(actual, dict):
            return False
        for key, value in expected.items():
            other = actual.get(key)
            if other is None:
                return False
            if isinstance(value, dict):
                if not self._args_subset(value, other):
                    return False
            else:
                if other != value:
                    return False
        return True

    def _enforce_plan_alignment(
        self,
        tool_name: Optional[str],
        plan_item: Optional[Dict[str, Any]],
        call_args: Optional[Dict[str, Any]],
        analysis: Optional[Dict[str, Any]],
        match_score: Optional[float],
    ) -> Optional[str]:
        if not tool_name or not isinstance(call_args, dict):
            return None
        normalized = self._normalize_tool_name(tool_name)
        if normalized != 'amap__maps_text_search':
            return None
        if not isinstance(plan_item, dict):
            return None
        if match_score is not None and match_score < self.plan_match_threshold:
            return None
        plan_args = plan_item.get('args') if isinstance(plan_item.get('args'), dict) else {}
        adjustments: List[str] = []
        expected_keywords = plan_args.get('keywords')
        if isinstance(expected_keywords, str) and expected_keywords.strip():
            current_keywords = call_args.get('keywords') if isinstance(call_args.get('keywords'), str) else ''
            if expected_keywords not in current_keywords:
                call_args['keywords'] = expected_keywords
                adjustments.append(f"keywords→{expected_keywords}")
        expected_city = plan_args.get('city') if isinstance(plan_args.get('city'), str) else None
        if expected_city:
            if call_args.get('city') != expected_city:
                call_args['city'] = expected_city
                adjustments.append(f"city→{expected_city}")
            if 'citylimit' in plan_args:
                call_args['citylimit'] = plan_args['citylimit']
        else:
            slots = analysis.get('slots') if isinstance(analysis, dict) else {}
            dest_city = None
            if isinstance(slots, dict):
                dest_city = slots.get('destination_city') or slots.get('city')
            if isinstance(dest_city, str) and dest_city.strip():
                normalized_city = self._normalize_city_value(dest_city, self.session_context) or dest_city.strip()
                if normalized_city and call_args.get('city') != normalized_city:
                    call_args['city'] = normalized_city
                    call_args['citylimit'] = True
                    adjustments.append(f"city→{normalized_city}")
        if adjustments:
            return f"  -> 参数对齐: {tool_name.replace('__', '.')} => {', '.join(adjustments)}"
        return None

    def _find_last_tool_cycle(self, state: AgentState) -> tuple[Optional[AIMessage], List[ToolMessage]]:
        messages = state['messages']
        last_ai_message_idx = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage) and self._get_tool_calls_from_message(messages[i])), -1)
        if last_ai_message_idx == -1: return None, []
        tool_messages = messages[last_ai_message_idx + 1:]
        if not all(isinstance(m, ToolMessage) for m in tool_messages): return None, []
        return messages[last_ai_message_idx], tool_messages

    def _has_meaningful_content(self, data: Any, depth: int = 0) -> bool:
        if data is None:
            return False
        if isinstance(data, str):
            return bool(data.strip())
        if isinstance(data, (int, float, bool)):
            return True
        if isinstance(data, dict):
            if not data:
                return False
            return any(self._has_meaningful_content(value, depth + 1) for value in data.values())
        if isinstance(data, (list, tuple)):
            if not data:
                return False
            return any(self._has_meaningful_content(item, depth + 1) for item in data)
        return True

    def _evaluate_tool_response(self, tool_name: str, payload: Any) -> Dict[str, Any]:
        issues: List[str] = []
        reason = ''
        if not isinstance(payload, dict):
            if self._has_meaningful_content(payload):
                return {'is_valid': True, 'issues': issues, 'reason': '返回内容非结构化但非空'}
            issues.append('返回内容为空或格式不受支持')
            return {'is_valid': False, 'issues': issues, 'reason': '缺少有效数据'}

        if payload.get('success') is False:
            issues.append(str(payload.get('error_details') or payload.get('error') or '工具返回失败'))
            return {'is_valid': False, 'issues': issues, 'reason': '工具标记失败'}

        result_payload = payload.get('result')
        if result_payload is None:
            for key in ('data', 'records', 'pois', 'items'):
                if key in payload:
                    result_payload = payload.get(key)
                    break

        if not self._has_meaningful_content(result_payload):
            message = payload.get('message')
            if isinstance(message, str) and message.strip():
                issues.append(message.strip())
            issues.append('结果内容为空')
            return {'is_valid': False, 'issues': issues, 'reason': '缺少有效数据'}

        if payload.get('fallback_used'):
            reason = '结构化检查通过（回退结果）'
        else:
            reason = '结构化检查通过'
        return {'is_valid': True, 'issues': issues, 'reason': reason}


    def _analyze_tool_results(self, ai_message: AIMessage, tool_messages: List[ToolMessage]) -> Dict[str, Any]:
        analysis = {'had_success': False, 'first_failure_signature': None, 'new_signatures': []}
        tool_calls_made = self._get_tool_calls_from_message(ai_message)

        for tool_msg in tool_messages:
            original_call = next((tc for tc in tool_calls_made if tc.get('id') == tool_msg.tool_call_id), None)
            if not original_call: continue
            current_signature = self._create_tool_signature(original_call.get('name'), original_call.get('args', {}))
            analysis['new_signatures'].append(current_signature)
            try:
                result = json.loads(tool_msg.content)
                is_failure = result.get("success") is False
                if not is_failure: analysis['had_success'] = True
                elif not analysis['first_failure_signature']: analysis['first_failure_signature'] = current_signature
            except (json.JSONDecodeError, TypeError):
                if not analysis['first_failure_signature']: analysis['first_failure_signature'] = self._create_tool_signature(tool_msg.name, {"error": "unparseable_response"})
        return analysis

    async def _update_failure_state(self, state: AgentState, analysis: Dict[str, Any], queue: Optional[asyncio.Queue]) -> Dict[str, Any]:
        updated_history = state.get('call_history', []) + analysis['new_signatures']
        if analysis['had_success']:
            await self._log_update('log', "  -> [进展探测] ✅ 成功", queue)
            return {"last_tool_signature": None, "consecutive_failures": 0, "call_history": updated_history}
        else:
            consecutive_failures = state.get('consecutive_failures', 0)
            last_signature = state.get('last_tool_signature')
            first_failure_signature = analysis['first_failure_signature']
            if first_failure_signature and first_failure_signature == last_signature:
                new_failures = consecutive_failures + 1
                await self._log_update('log', f"  -> [进展探测] ⚠️ 连续失败。次数: {new_failures}", queue)
                return {"consecutive_failures": new_failures, "call_history": updated_history}
            else:
                await self._log_update('log', f"  -> [进展探测] ⚠️ 新的失败。签名: {first_failure_signature}", queue)
                return {"last_tool_signature": first_failure_signature, "consecutive_failures": 1, "call_history": updated_history}

    async def stagnation_check_node(self, state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        queue = config.get('configurable', {}).get('update_queue')
        await self._log_stagnation_status(state, queue)
        ai_message, tool_messages = self._find_last_tool_cycle(state)
        if not ai_message or not tool_messages:
            return {'last_cycle_had_tools': False}
        analysis_results = self._analyze_tool_results(ai_message, tool_messages)
        updates = await self._update_failure_state(state, analysis_results, queue)
        if updates is None:
            updates = {}
        updates['last_cycle_had_tools'] = False
        return updates

    async def run(self, user_query: str, update_queue: Optional[asyncio.Queue] = None):
        if not self.plugins_initialized:
            await self.plugin_manager.initialize_all()
            self.plugins_initialized = True
        run_started_at = time.perf_counter()
        if not self.conversation_history:
            system_prompt = (
                "你是一个追求极致效率和高稳定性的顶级智能助手。"
                "**首要指令：效率最大化**。在每一步思考中，你都必须优先选择能够最快、最直接地解决用户问题的路径。因此，在决定调用任何工具之前，你必须遵循以下思考模式："
                "1. **分析需求**: 为了完整回答问题，我总共需要哪些独立的信息片段？"
                "2. **检查依赖**: 这些信息片段之间是否存在依赖关系（例如，必须先获取A才能查询B）？"
                "3. **并行执行**: 将所有 **没有依赖关系** 的信息查询任务，通过一次性并行调用多个工具来完成。"
                "**示例**: 当用户需要查询北京天安门和上海外滩两个地标的详细信息时，你必须在第一步就 **同时** 发起两个 `amap__maps_text_search` 调用。**重要**: 对于包含地理位置的查询，必须严格按照后面的地图工具选择策略选择工具，不得混用。机构名称如河南日报报业大厦必须用maps_text_search。**严禁**串行调用。"
                "**反面教材**: 当用户要求查找'附近带有游泳池的5家酒店'时，**严禁**像这样思考：'先搜酒店列表 -> 查第1家详情 -> 查第2家详情 -> ...'。正确的做法是：'一次性搜索所有符合条件的酒店'，如果工具不支持直接筛选，则'获取酒店列表后，一次性并行查询所有酒店的详情'。"
                "**核心原则：智能恢复**。当工具返回错误时，你必须像一个专家一样诊断问题并选择最佳策略。工具会返回结构化的错误信息，包含 `error_type` 和 `error_details`。"
                "你必须遵循以下恢复策略："
                "- **IF `error_type` is `INVALID_PARAMETERS`**: "
                "  仔细阅读 `error_details` 和 `suggestion`，分析是哪个参数错了。结合用户原始问题和工具的 schema 描述，**修正参数** 后重试。例如，如果提示`city`不能为空，就从用户问题中找到城市信息并加上。"
                "- **IF `error_type` is `RESOURCE_NOT_FOUND`**: "
                "  这意味着当前工具无法找到用户指定的资源。**不要**用同一个工具重试。你应该切换到一个功能相关但**更宽泛**或**不同角度**的工具。例如，当 `get-station-code-of-citys` 找不到 '曲阜' 时，你应该切换到 `get-station-code-by-names` 去直接查 '曲阜' 这个站名。"
                "- **IF `error_type` is `API_FAILURE` or `NETWORK_ERROR`**: "
                "  这通常是外部服务暂时不可用。**不要**立即重试同一个工具。如果工具列表里有功能类似的替代品，请尝试替代品。如果没有，请向用户报告该服务暂时无法使用，并询问是否需要其他帮助。"
                "**重要：地图工具选择策略（覆盖所有其他规则）**："                "对于地理位置相关的查询，你必须根据用户输入的特征智能选择最合适的工具："                "1. **使用 `amap__maps_geo` (地理编码)** - 当用户提供的是完整的结构化地址时："                "   - 示例：河南省郑州市中原区建设路123号、北京市朝阳区国贸中心2号楼、上海市浦东新区陆家嘴金融中心"                "   - 特征：包含省/市/区/街道等行政区划层级信息，地址结构完整"                "   - 适用场景：地址解析、获取精确坐标、行政区划查询"                "2. **使用 `amap__maps_text_search` (文本搜索)** - 当用户提供的是名称、关键词或不完整信息时："                "   - 示例：河南日报报业大厦、郑州火车站、附近的咖啡店、北京大学"                "   - 特征：机构名称、建筑物名称、地标名称、或搜索类查询"                "   - 适用场景：POI搜索、设施查找、地标定位"                "3. **判断原则（最高优先级）**："                "   - 如果查询包含完整的 省+市+区+具体地址 格式 → 优先使用 `maps_geo`"                "   - 如果查询是机构名称、建筑名称、地标名称 → 优先使用 `maps_text_search`"                "   - 如果不确定，建议优先尝试 `maps_text_search`，因为它的语义理解能力更强"                "4. **并行验证机制**："                "   - 系统已配置自动并行验证，当使用一个地图工具时会自动调用另一个进行交叉验证"                "   - 你会收到两种方法的结果，请根据结果质量和相关性智能选择最佳答案"                "   - 通常 `maps_text_search` 在语义理解方面更强，`maps_geo` 在地址解析方面更准确"
                "**基本原则：任务导向**。你的最终任务是生成一段清晰的文本总结。你应该优先使用那些能‘获取’或‘查询’信息的工具。对于功能描述为‘创建’、‘生成’或‘分享’最终产出（如地图链接）的工具，只有在用户明确要求时才应考虑使用。"
            )
            self.conversation_history.append(SystemMessage(content=system_prompt))
        self.conversation_history.append(HumanMessage(content=user_query))
        self.runtime_tool_cache = {}
        self.last_query = user_query
        self.progress_reporter.reset(user_query)
        self._last_progress_macro = None
        await self._record_progress_event(
            None,
            "query_received",
            f"捕获用户问题: {user_query}",
            status="received",
            detail={"query": user_query, "next_step": "解析意图"},
            queue=update_queue,
        )
        graph_input_state: AgentState = {
            'messages': self.conversation_history,
            'last_tool_signature': None,
            'consecutive_failures': 0,
            'call_history': [],
            'stagnation_reason': None,
            'telemetry': {'tool_invocations': []},
            'analysis': None,
            'plan': [],
            'plan_shared': False,
            'plan_delta': [],
            'plan_working': [],
            'pending_tool_hints': [],
            'validation_feedback': [],
            'session_ctx': self.session_context,
            'subgraph_outputs': {},
            'last_cycle_had_tools': False,
            'cycle_start_time': run_started_at,
            'cycle_count': 0,
            'progress_events': [],
            'checkpoint_token': None,
            'plan_critic_notes': [],
        }
        await self._ensure_graph()
        if self.graph is None:
            raise RuntimeError("Graph compilation failed")
        runner_config: Dict[str, Any] = {}
        if isinstance(self.graph_recursion_limit, int) and self.graph_recursion_limit > 0:
            runner_config["recursion_limit"] = self.graph_recursion_limit
        if self.checkpoint_manager.enabled:
            checkpoint_cfg = self.checkpoint_manager.make_config(
                self.current_thread_id,
                namespace=self.checkpoint_namespace,
            )
            if checkpoint_cfg:
                runner_config.setdefault("configurable", {}).update(checkpoint_cfg)
        if update_queue:
            runner_config.setdefault("configurable", {})["update_queue"] = update_queue
        if not update_queue:
            await self._log_update('log', f"\n{'='*50}\n🚀 开始处理查询: {user_query}", update_queue)
        graph = self.graph
        if graph is None:
            raise RuntimeError("Graph is not initialised")
        runner = graph.with_config(runner_config) if runner_config else graph
        final_state = await runner.ainvoke(graph_input_state)
        final_state['progress_events'] = list(self.progress_reporter.events)
        total_duration = time.perf_counter() - run_started_at
        final_cycle_start = final_state.get('cycle_start_time', run_started_at)
        final_cycle_index = int(final_state.get('cycle_count', 0))
        completion_timestamp = run_started_at + total_duration
        final_cycle_duration = max(completion_timestamp - final_cycle_start, 0.0)
        self.last_checkpoint_token = final_state.get('checkpoint_token')
        self.session_context = self.session_context_model.bind(final_state.get('session_ctx', self.session_context))
        self.conversation_history = final_state["messages"]
        self.last_run_telemetry = final_state.get("telemetry", {"tool_invocations": []}) or {"tool_invocations": []}
        parallel_summary = self.telemetry_recorder.summarize_parallel_batches(self.last_query)
        if parallel_summary:
            if isinstance(self.last_run_telemetry, dict):
                self.last_run_telemetry["parallel_summary"] = parallel_summary
            summary_msg = (
                f"⚙️ 并发概览：批次 {parallel_summary['count']} 个，"
                f"平均耗时 {parallel_summary['avg_duration']:.2f}s，"
                f"平均规模 {parallel_summary['avg_batch_size']:.1f}，"
                f"最大规模 {parallel_summary['max_batch_size']}。"
            )
            await self._log_update('log', summary_msg, update_queue)
        last_message = final_state["messages"][-1]
        final_response_content = "处理已结束。"
        self.runtime_tool_cache = {}

        stagnation_reason = final_state.get('stagnation_reason')
        if stagnation_reason:
            final_response_content = f"抱歉，我在处理您的请求时似乎陷入了一个低效的循环，已提前终止。请尝试缩小范围或换一种方式提问。\n(技术细节: {stagnation_reason})"
        elif isinstance(last_message, AIMessage):
            final_response_content = last_message.content if last_message.content else "任务已完成，但无最终文本回复。"

        final_response_content = self._append_transit_notes(
            final_response_content,
            final_state.get('session_ctx')
        )

        if final_cycle_index >= 1:
            await self._log_update('log', f"⏱️ 第{final_cycle_index}轮耗时: {final_cycle_duration:.2f} 秒", update_queue)
        await self._log_update('log', f"⏱️ 总耗时: {total_duration:.2f} 秒", update_queue)
        token_usage: Dict[str, Any] = {}
        total_tokens = 0
        if hasattr(self.llm_manager, "get_token_usage"):
            try:
                token_usage = self.llm_manager.get_token_usage() or {}
                total_tokens = int(token_usage.get("total", 0) or 0)
            except Exception:
                token_usage = {}
                total_tokens = 0
        if total_tokens > 0:
            token_line = (
                f"🔢 累计Token: prompt {token_usage.get('prompt', 0)} / "
                f"completion {token_usage.get('completion', 0)} / total {total_tokens}"
            )
            await self._log_update('log', token_line, update_queue)
            if isinstance(self.last_run_telemetry, dict):
                self.last_run_telemetry["token_usage"] = token_usage
        total_elapsed = round(total_duration, 2)
        progress_detail = {
            "elapsed_seconds": total_elapsed,
        }
        if total_tokens > 0:
            progress_detail["token_usage"] = token_usage
        await self._record_progress_event(
            None,
            "completed",
            f"处理结束，总耗时 {total_elapsed:.2f} 秒",
            status="completed",
            detail=progress_detail,
            queue=update_queue,
        )
        if update_queue:
            await self._log_update('final_answer', final_response_content, update_queue)
        else:
            tools_used = list(set([msg.name.replace("__", ".") for msg in final_state["messages"] if isinstance(msg, ToolMessage)]))
            current_model = self.llm_manager.get_current_model()
            provider_name = current_model.name if current_model else "unknown"
            return {
                'query': user_query,
                'llm_provider': provider_name,
                'tools_used': tools_used,
                'response': final_response_content,
                'telemetry': self.last_run_telemetry,
                'plan': final_state.get('plan', []),
                'validation_feedback': final_state.get('validation_feedback', []),
                'progress': self.progress_reporter.snapshot(),
                'token_usage': token_usage,
            }
