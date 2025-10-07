from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

class GeoSubgraph(PlanProvider):
    name = "geo"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        slots = (analysis or {}).get('slots', {}) if isinstance(analysis, dict) else {}
        score = 0.0
        reason = []
        if slots.get('origin_address') or slots.get('destination_address'):
            score = 0.8
            reason.append('has-address')
        return score, ','.join(reason) if reason else 'no-address'

    def requires(self) -> Set[str]:
        return set()

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        # 占位：返回空或轻计划（依赖现有 slot_filler），不改变行为
        return []
