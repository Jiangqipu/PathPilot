import asyncio
import json

from src.graph.critics import PlanCritic
from src.plan_manager import PlanManager
from src.commands import CommandRegistry


class DummyLLM:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0
        self.last_prompt = None
        self.last_user_content = None

    async def structured_decision(self, system_prompt: str, user_content: str, temperature: float = 0.0):
        self.calls += 1
        self.last_prompt = system_prompt
        self.last_user_content = user_content
        return self.payload


def _sample_plan():
    return [
        {
            "tool": "amap__maps_weather",
            "status": PlanManager.STATUS_PENDING,
            "priority": 5.0,
            "adjusted_priority": 5.0,
            "metadata": {},
        },
        {
            "tool": "12306__get-tickets",
            "status": PlanManager.STATUS_PENDING,
            "priority": 4.0,
            "adjusted_priority": 4.0,
            "metadata": {},
        },
        {
            "tool": "amap__maps_geo",
            "status": PlanManager.STATUS_SUCCEEDED,
            "priority": 6.0,
            "adjusted_priority": 6.0,
            "metadata": {},
        },
    ]


def test_plan_critic_applies_llm_decision():
    plan_manager = PlanManager()
    registry = CommandRegistry()
    llm = DummyLLM(
        {
            "max_parallel": 3,
            "promote": ["12306__get-tickets"],
            "defer": ["amap__maps_weather"],
            "notes": ["优先确保车票信息"],
        }
    )
    critic = PlanCritic(llm, plan_manager, registry)

    plan = _sample_plan()

    decision = asyncio.run(
        critic.evaluate(
            query="测试",
            plan=plan,
            analysis={"category": "travel_itinerary"},
            session={},
            subgraph_outputs={},
        )
    )

    assert decision is not None
    assert decision.max_parallel == 3
    # promoted tool should move to first pending slot
    ordered_tools = [item["tool"] for item in decision.plan if item["status"] == PlanManager.STATUS_PENDING]
    assert ordered_tools[0] == "12306__get-tickets"
    assert any("车票" in note for note in decision.notes)
    payload = json.loads(llm.last_user_content)
    assert "city_context" not in payload  # no session context provided


def test_plan_critic_fallback_parallel_hint():
    plan_manager = PlanManager()
    registry = CommandRegistry()
    llm = DummyLLM(None)
    critic = PlanCritic(llm, plan_manager, registry)

    plan = [
        {
            "tool": "amap__maps_text_search",
            "status": PlanManager.STATUS_PENDING,
            "priority": 5.0,
            "adjusted_priority": 5.0,
            "metadata": {},
        },
        {
            "tool": "amap__maps_search_detail",
            "status": PlanManager.STATUS_PENDING,
            "priority": 4.5,
            "adjusted_priority": 4.5,
            "metadata": {},
        },
        {
            "tool": "amap__maps_around_search",
            "status": PlanManager.STATUS_PENDING,
            "priority": 4.0,
            "adjusted_priority": 4.0,
            "metadata": {},
        },
    ]

    decision = asyncio.run(
        critic.evaluate(
            query="寻找附近酒店",
            plan=plan,
            analysis={"category": "hotel_search"},
            session={},
            subgraph_outputs={},
        )
    )

    assert decision is not None
    # Fallback heuristics should suggest increasing parallelism when multiple pending tasks exist
    assert decision.max_parallel is not None
    assert decision.max_parallel >= 3


def test_plan_critic_captures_context_notes():
    plan_manager = PlanManager()
    registry = CommandRegistry()
    llm = DummyLLM(None)
    critic = PlanCritic(llm, plan_manager, registry)

    plan = _sample_plan()
    session = {
        "city_aliases": {
            "郑州市": "郑州",
            "郑州": "郑州",
            "曲阜市": "曲阜",
        },
        "plan_critic_parallel_limit": 4,
        "plan_parallel_baseline": 3,
    }

    decision = asyncio.run(
        critic.evaluate(
            query="测试上下文",
            plan=plan,
            analysis={},
            session=session,
            subgraph_outputs={},
        )
    )

    assert decision is not None
    payload = json.loads(llm.last_user_content)
    assert payload["city_context"][0]["canonical"] in {"郑州", "曲阜"}
    assert payload["parallel_state"]["current_limit"] == 4
    assert any(note.startswith("城市归一化覆盖") for note in decision.notes)
    assert any(note.startswith("并发上下文") for note in decision.notes)
    assert decision.context["parallel_state"]["baseline_limit"] == 3


def test_plan_critic_apply_overrides_updates_ceiling_and_temperature():
    plan_manager = PlanManager()
    registry = CommandRegistry()
    llm = DummyLLM(None)
    critic = PlanCritic(llm, plan_manager, registry)

    assert critic.max_parallel_ceiling == 8
    assert critic.priority_boost == 1.4
    default_prompt = critic.system_prompt

    critic.apply_overrides(
        {
            "max_parallel_ceiling": 5,
            "priority_boost": 2.1,
            "llm_temperature": 0.05,
            "system_prompt": "custom prompt",
        },
        defaults={
            "max_parallel_ceiling": 6,
            "priority_boost": 1.2,
            "llm_temperature": 0.25,
            "system_prompt": default_prompt,
        },
    )
    assert critic.max_parallel_ceiling == 5
    assert critic.priority_boost == 2.1
    assert critic.llm_temperature == 0.05

    critic.apply_overrides(
        None,
        defaults={
            "max_parallel_ceiling": 9,
            "priority_boost": 1.0,
            "llm_temperature": 0.3,
            "system_prompt": default_prompt,
        },
    )
    assert critic.max_parallel_ceiling == 9
    assert critic.priority_boost == 1.0
    assert critic.llm_temperature == 0.3
    assert critic.system_prompt == default_prompt
