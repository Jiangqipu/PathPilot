from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from ..base.subgraph import PlanProvider
from src.rules_registry import get_rules_registry


def _transit_triggers() -> Tuple[str, ...]:
    rules = get_rules_registry()
    triggers = rules.transit_triggers()
    return triggers if triggers else ("公交", "地铁", "公共交通", "换乘")


def _norm_city(val: Optional[str]) -> Optional[str]:
    if not val:
        return None
    txt = str(val).strip()
    if txt.endswith("市") and len(txt) > 1:
        return txt[:-1]
    return txt


class TransitSubgraph(PlanProvider):
    name = "transit"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        q = (analysis or {}).get("original_query", "") if isinstance(analysis, dict) else ""
        cat = (analysis or {}).get("category") if isinstance(analysis, dict) else None
        features = (analysis or {}).get("features", []) if isinstance(analysis, dict) else []

        triggers = _transit_triggers()
        has_direct_keyword = isinstance(q, str) and any(token in q for token in triggers)
        has_transit_feature = any(
            isinstance(f, str) and any(token in f for token in triggers)
            for f in (features or [])
        )
        if has_direct_keyword or (cat in {"route", "travel_itinerary", "transit"}) or has_transit_feature:
            return 0.8, "transit-candidate"
        return 0.0, "no-transit-signal"

    def requires(self) -> Set[str]:
        return {"geo"}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        """计划项由模板驱动生成，此处保留兼容性入口。"""
        return []
