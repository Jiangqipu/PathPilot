from typing import Dict

from src.slot_filler import SlotFiller


def test_generate_plan_respects_configured_weather_tool(monkeypatch):
    filler = SlotFiller()
    def fake_plan_defaults() -> Dict[str, Dict[str, object]]:
        return {
            "weather": {"tool": "mock__weather_tool", "priority": 2.0}
        }
    monkeypatch.setattr(filler._rules, "plan_defaults", fake_plan_defaults)
    analysis = filler.analyze("郑州天气怎样")
    plan = filler.generate_plan(analysis, {"geo_cache": {}, "station_codes": {}})
    assert plan[0]["tool"] == "mock__weather_tool"
    assert plan[0]["priority"] == 2.0
