from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set, Optional
from ..base.subgraph import PlanProvider
import os
import json


def _load_transit_triggers() -> List[str]:
    """Load transit triggers from config/intent_rules.json if present."""
    try:
        cfg = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "..", "config", "intent_rules.json")
        )
        if os.path.exists(cfg):
            with open(cfg, "r", encoding="utf-8") as f:
                payload = json.load(f) or {}
            arr = payload.get("transit_triggers")
            if isinstance(arr, list) and arr:
                return [str(x) for x in arr]
    except Exception:
        pass
    return ["公交", "地铁", "公共交通", "换乘"]


TRANSIT_TRIGGERS = _load_transit_triggers()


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

        has_transit_feature = any(
            isinstance(f, str) and ("公交" in f or "地铁" in f or "公共交通" in f)
            for f in (features or [])
        )
        if any(k in q for k in TRANSIT_TRIGGERS) or (cat in {"route", "travel_itinerary", "transit"}) or has_transit_feature:
            return 0.8, "transit-candidate"
        return 0.0, "no-transit-signal"

    def requires(self) -> Set[str]:
        return {"geo"}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        sess = (state or {}).get("session_context", {}) if isinstance(state, dict) else {}
        geo_cache = sess.get("geo_cache", {}) if isinstance(sess, dict) else {}
        if isinstance(geo_cache, dict) and "origin" in geo_cache and "destination" in geo_cache:
            origin_loc = (geo_cache.get("origin") or {}).get("location")
            dest_loc = (geo_cache.get("destination") or {}).get("location")
            slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
            city = _norm_city(slots.get("origin_city") or slots.get("city"))
            cityd = _norm_city(slots.get("destination_city"))
            items.append({
                "tool": "amap__maps_direction_transit_integrated",
                "args": {"origin": origin_loc, "destination": dest_loc, "city": city or None, "cityd": cityd or None},
                "priority": 3.2,
                "metadata": {"type": "transit", "source": "subgraph:transit"}
            })
        return items
