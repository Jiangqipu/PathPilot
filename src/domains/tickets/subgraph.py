from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

class TicketsSubgraph(PlanProvider):
    name = "tickets"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        q = (analysis or {}).get('original_query','') if isinstance(analysis, dict) else ''
        if any(k in q for k in ['火车','高铁','车票','票']):
            return 0.7,'ticket-intent'
        return 0.0,'no-ticket'

    def requires(self) -> Set[str]:
        return {'date'}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        return []
