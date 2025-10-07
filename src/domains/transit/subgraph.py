from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

TRANSIT_TRIGGERS = ['公交','地铁','公共交通','换乘']

class TransitSubgraph(PlanProvider):
    name = "transit"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        q = (analysis or {}).get('original_query','') if isinstance(analysis, dict) else ''
        if any(k in q for k in TRANSIT_TRIGGERS):
            return 0.8,'keywords-transit'
        return 0.0,'no-transit-keyword'

    def requires(self) -> Set[str]:
        return {'geo'}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        return []
