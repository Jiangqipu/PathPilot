import types

from src.commands import CommandRegistry
from src.graph.critics import PlanCritic
from src.langgraph_app import LangGraphApp
from src.plan_manager import PlanManager


class DummyLLM:
    async def structured_decision(self, *args, **kwargs):
        return None


class DummyDomainPlanner:
    def __init__(self) -> None:
        self.overrides = None

    def apply_overrides(self, payload):
        self.overrides = payload


class DummyModelPolicy:
    def __init__(self) -> None:
        self.overrides = None

    def apply_overrides(self, payload):
        self.overrides = payload


def _make_app() -> LangGraphApp:
    app = object.__new__(LangGraphApp)
    app.plan_manager = PlanManager()
    app.command_registry = CommandRegistry()
    app.plan_critic = PlanCritic(DummyLLM(), app.plan_manager, app.command_registry)
    app.domain_planner = DummyDomainPlanner()
    app.model_policy = DummyModelPolicy()
    app.plan_critic_enabled = True
    app._baseline_plan_critic_enabled = True
    app._baseline_plan_critic_config = {
        "max_parallel_ceiling": app.plan_critic.max_parallel_ceiling,
        "priority_boost": app.plan_critic.priority_boost,
        "llm_temperature": app.plan_critic.llm_temperature,
        "system_prompt": app.plan_critic.system_prompt,
    }
    app.stage_groups = {}
    app.plan_type_labels = {}
    app.plan_type_overrides = {}
    app.tool_action_overrides = {}
    app._baseline_stage_groups = {}
    app._baseline_plan_type_labels = {}
    app._baseline_plan_type_overrides = {}
    app._baseline_tool_action_overrides = {}
    app.plan_match_threshold = 0.6
    app._base_plan_match_threshold = 0.6
    app.max_parallel_tools = 8
    app._baseline_max_parallel = 8
    app.graph_recursion_limit = 80
    app.prefetch_cfg = {}
    return app


def test_apply_overrides_updates_plan_critic_settings():
    app = _make_app()

    overrides = {
        "execution": {
            "max_parallel_tools": 6,
            "plan_match_threshold": 0.55,
            "plan_critic_enabled": False,
        },
        "plan_critic": {
            "enabled": True,
            "max_parallel_ceiling": 4,
            "priority_boost": 1.8,
            "llm_temperature": 0.1,
        },
    }

    LangGraphApp._apply_overrides(app, overrides)

    assert app.max_parallel_tools == 6
    assert app.plan_match_threshold == 0.55
    # plan_critic.enabled from section should override execution toggle
    assert app.plan_critic_enabled is True
    assert app.plan_critic.max_parallel_ceiling == 4
    assert app.plan_critic.priority_boost == 1.8
    assert app.plan_critic.llm_temperature == 0.1
    assert app._baseline_plan_critic_config["max_parallel_ceiling"] == 4
    assert app._baseline_plan_critic_config["system_prompt"] == app.plan_critic.system_prompt
    assert app._baseline_plan_critic_enabled is True
