from __future__ import annotations

from src.tool_strategy_registry import ToolStrategyRegistry


def test_plan_type_labels_and_overrides() -> None:
    registry = ToolStrategyRegistry(auto_reload=False)
    labels = registry.plan_type_labels()
    overrides = registry.plan_type_overrides()

    assert labels.get("transit") == "公共交通"
    assert overrides.get("amap__maps_direction_transit_integrated") == "transit"
    assert overrides.get("amap__maps_weather") == "weather"


def test_tool_entry_defaults_empty() -> None:
    registry = ToolStrategyRegistry(auto_reload=False)
    assert registry.tool_entry("amap__maps_geo") == {}
