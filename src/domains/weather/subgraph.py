from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider


class WeatherSubgraph(PlanProvider):
    name = "weather"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        cat = (analysis or {}).get("category")
        if cat == "weather":
            return 0.95, "category=weather"
        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        if slots.get("city") or slots.get("location") or slots.get("destination_city"):
            return 0.6, "slot-weather"
        return 0.0, "not-weather"

    def requires(self) -> Set[str]:
        return set()

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        """计划项交由模板渲染，节点只负责评分。"""
        return []
