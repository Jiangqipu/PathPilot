from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Set, Tuple

from ..base.subgraph import PlanProvider


def _load_poi_suffixes() -> Tuple[str, ...]:
    """Load POI suffixes from config/intent_rules.json; fallback to defaults."""
    try:
        cfg = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "config", "intent_rules.json")
        )
        if os.path.exists(cfg):
            with open(cfg, "r", encoding="utf-8") as f:
                payload = json.load(f) or {}
            arr = payload.get("poi_suffixes")
            if isinstance(arr, list) and arr:
                return tuple(str(x) for x in arr)
    except Exception:
        pass
    return (
        "站",
        "大厦",
        "集团",
        "酒店",
        "中心",
        "广场",
        "大学",
        "医院",
        "景区",
        "公园",
        "机场",
        "车站",
        "宾馆",
        "公司",
        "科技园",
    )


POI_SUFFIXES = _load_poi_suffixes()


def _looks_like_poi_name(text: Optional[str]) -> bool:
    if not text:
        return False
    t = str(text)
    return any(t.endswith(s) for s in POI_SUFFIXES) or len(t) <= 10


def _sanitize_city_field(city: Optional[str]) -> Optional[str]:
    if not city:
        return None
    cleaned = str(city).strip()
    if cleaned.endswith("市") and len(cleaned) > 1:
        cleaned = cleaned[:-1]
    return cleaned or None


def _text_args_for_address(address: str, city: Optional[str]) -> Dict[str, Any]:
    args: Dict[str, Any] = {"keywords": address}
    normalized_city = _sanitize_city_field(city)
    if normalized_city:
        args["city"] = normalized_city
        args["citylimit"] = True
    else:
        args["citylimit"] = False
    return args


def _geo_args(address: str, city: Optional[str]) -> Dict[str, Any]:
    args = {"address": address}
    normalized_city = _sanitize_city_field(city)
    if normalized_city:
        args["city"] = normalized_city
    return args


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
        items: List[Dict[str, Any]] = []
        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        sess = (state or {}).get("session_context", {}) if isinstance(state, dict) else {}
        geo_cache = sess.get("geo_cache", {}) if isinstance(sess, dict) else {}

        if slots.get("origin_address") and "origin" not in geo_cache:
            origin_addr = slots.get("origin_address")
            origin_city = slots.get("origin_city")
            if _looks_like_poi_name(origin_addr):
                items.append(
                    {
                        "tool": "amap__maps_text_search",
                        "args": _text_args_for_address(origin_addr, origin_city),
                        "priority": 6.2,
                        "metadata": {"slot_key": "origin", "type": "poi_text", "source": "subgraph:geo"},
                    }
                )
            items.append(
                {
                    "tool": "amap__maps_geo",
                    "args": _geo_args(origin_addr, origin_city),
                    "priority": 6.0,
                    "metadata": {"slot_key": "origin", "type": "geo", "source": "subgraph:geo"},
                }
            )

        if slots.get("destination_address") and "destination" not in geo_cache:
            dest_addr = slots.get("destination_address")
            dest_city = slots.get("destination_city")
            if _looks_like_poi_name(dest_addr):
                items.append(
                    {
                        "tool": "amap__maps_text_search",
                        "args": _text_args_for_address(dest_addr, dest_city),
                        "priority": 6.2,
                        "metadata": {"slot_key": "destination", "type": "poi_text", "source": "subgraph:geo"},
                    }
                )
            items.append(
                {
                    "tool": "amap__maps_geo",
                    "args": _geo_args(dest_addr, dest_city),
                    "priority": 6.0,
                    "metadata": {"slot_key": "destination", "type": "geo", "source": "subgraph:geo"},
                }
            )

        return items
