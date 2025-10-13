from __future__ import annotations

from typing import Any, Dict, List, Set, Tuple

from ..base.subgraph import PlanProvider


class LocationSubgraph(PlanProvider):
    name = "location"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        has_origin = bool(slots.get("origin_address"))
        has_destination = bool(slots.get("destination_address"))
        if has_origin or has_destination:
            return 0.92, "needs-location"
        return 0.0, "no-location-slots"

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        """计划由模板定义，节点维持评分行为。"""
        return []

    def requires(self) -> Set[str]:
        return set()
