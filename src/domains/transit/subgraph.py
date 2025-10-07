from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set, Optional
from ..base.subgraph import PlanProvider

TRANSIT_TRIGGERS = [公交,地铁,公共交通,换乘]

def _norm_city(val: Optional[str]) -> str:
    if not val:
        return 
    txt = val.strip()
    return txt[:-1] if txt.endswith(市) and len(txt) > 1 else txt

class TransitSubgraph(PlanProvider):
    name = transit

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        q = (analysis or {}).get(original_query,) if isinstance(analysis, dict) else 
        if any(k in q for k in TRANSIT_TRIGGERS):
            return 0.8,keywords-transit
        return 0.0,no-transit-keyword

    def requires(self) -> Set[str]:
        return {geo}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        q = (analysis or {}).get(original_query,) if isinstance(analysis, dict) else 
        if not any(k in q for k in TRANSIT_TRIGGERS):
            return items
        sess = (state or {}).get(session_context, {}) if isinstance(state, dict) else {}
        geo_cache = sess.get(geo_cache, {}) if isinstance(sess, dict) else {}
        if isinstance(geo_cache, dict) and origin in geo_cache and destination in geo_cache:
            origin_loc = geo_cache.get(origin, {}).get(location)
            dest_loc = geo_cache.get(destination, {}).get(location)
            slots = (analysis or {}).get(slots, {}) if isinstance(analysis, dict) else {}
            city = _norm_city(slots.get(origin_city) or )
            cityd = _norm_city(slots.get(destination_city) or )
            items.append({
                tool: amap__maps_direction_transit_integrated,
                args: {origin: origin_loc, destination: dest_loc, city: city, cityd: cityd},
                priority: 3.2,
                metadata: {type: transit, source: subgraph:transit}
            })
        return items
