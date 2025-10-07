from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

class RoutingSubgraph(PlanProvider):
    name = "routing"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        cat = (analysis or {}).get('category')
        if cat in {'route','travel_itinerary'}:
            return 0.85,'category=route'
        return 0.0,'not-route'

    def requires(self) -> Set[str]:
        return {'geo'}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        return []
