from __future__ import annotations

from typing import Any, Dict, List, Set, Tuple

from ..base.subgraph import PlanProvider


class GeoSubgraph(PlanProvider):
    name = "geo"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        score = 0.0
        reason: List[str] = []
        if slots.get("origin_address") or slots.get("destination_address"):
            score = 0.8
            reason.append("has-address")
        return score, ",".join(reason) if reason else "no-address"

    def requires(self) -> Set[str]:
        return set()

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        """实际计划由模板驱动生成，这里仅保留评分逻辑。"""
        return []
