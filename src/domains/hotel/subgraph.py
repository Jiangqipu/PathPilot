from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

HOTEL_TRIGGERS = ['酒店','住宿','宾馆']

class HotelSubgraph(PlanProvider):
    name = "hotel"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        q = (analysis or {}).get('original_query','') if isinstance(analysis, dict) else ''
        features = (analysis or {}).get('features', []) if isinstance(analysis, dict) else []
        feature_hit = any(isinstance(f, str) and any(tag in f for tag in HOTEL_TRIGGERS) for f in (features or []))
        if any(k in q for k in HOTEL_TRIGGERS) or feature_hit:
            return 0.75,'hotel-demand'
        return 0.0,'no-hotel'

    def requires(self) -> Set[str]:
        return {'geo'}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        return []
