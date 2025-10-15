import asyncio
from typing import Any, Dict

import pytest

from src.intent_planner import LLMIntentPlanner
from src.slot_filler import SlotAnalysis
from src.langgraph_app import LangGraphApp


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio("asyncio")
async def test_llm_planner_uses_cache():
    calls: Dict[str, int] = {"count": 0}

    async def stub(query: str, session: Dict[str, Any], cfg: Dict[str, Any]):
        calls["count"] += 1
        return {
            "category": "weather",
            "slots": {"city": "郑州"},
            "features": ["天气"],
            "confidence": 0.9,
            "tasks": [{"name": "weather_lookup"}],
        }

    planner = LLMIntentPlanner(llm_manager=None, llm_call=stub)
    result, meta = await planner.analyze("郑州天气如何", {})
    assert result is not None
    assert meta["reason"] == "llm"
    assert calls["count"] == 1

    # 第二次命中缓存，不再调用LLM
    result2, meta2 = await planner.analyze("郑州天气如何", {})
    assert result2 is not None
    assert meta2["reason"] == "cache"
    assert calls["count"] == 1


@pytest.mark.anyio("asyncio")
async def test_llm_planner_low_confidence_falls_back():
    async def stub_low(query: str, session: Dict[str, Any], cfg: Dict[str, Any]):
        return {"category": "weather", "confidence": 0.2, "slots": {}}

    planner = LLMIntentPlanner(llm_manager=None, llm_call=stub_low)
    result, meta = await planner.analyze("信阳天气呢", {})
    assert result is None
    assert meta["reason"] == "low-confidence"
    assert meta["candidate"]["analysis_source"] == "llm"


def test_apply_llm_overlay_merges_slots():
    analysis = SlotAnalysis(category="general", slots={"query": "郑州天气"}, features=[], original_query="郑州天气")
    overlay = {
        "category": "weather",
        "slots": {"city": "郑州", "target_date": "2025-10-15"},
        "features": ["降水"],
        "confidence": 0.88,
        "tasks": [{"action": "fetch_weather"}],
    }
    app = object.__new__(LangGraphApp)
    LangGraphApp._apply_llm_overlay(app, analysis, overlay)
    assert analysis.category == "weather"
    assert analysis.slots["city"] == "郑州"
    assert analysis.slots["llm_confidence"] == 0.88
    assert analysis.slots["llm_tasks"] == overlay["tasks"]
    assert "降水" in analysis.features
