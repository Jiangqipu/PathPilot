from __future__ import annotations

from typing import Any, Dict, List, Tuple

from ..base.subgraph import PlanProvider
from src.rules_registry import get_rules_registry

_DEFAULT_POI_SUFFIXES = ("站", "大厦", "集团", "酒店", "中心", "广场", "大学", "医院", "景区", "公园", "公司", "宾馆")


def _poi_suffixes() -> Tuple[str, ...]:
    suffixes = get_rules_registry().poi_suffixes()
    return suffixes if suffixes else _DEFAULT_POI_SUFFIXES


def _entry_ready(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    if not payload.get("location"):
        return False
    quality = payload.get("quality")
    return quality in (None, "high", "medium")


class LocationSubgraph(PlanProvider):
    name = "location"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        has_origin = bool(slots.get("origin_address"))
        has_destination = bool(slots.get("destination_address"))
        if has_origin or has_destination:
            return 0.92, "needs-location"
        return 0.0, "no-location-slots"

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        session = (state or {}).get("session_context", {}) if isinstance(state, dict) else {}
        geo_cache = session.get("geo_cache", {}) if isinstance(session, dict) else {}

        plan_items: List[Dict[str, Any]] = []

        origin_entry = geo_cache.get("origin") if isinstance(geo_cache, dict) else None
        destination_entry = geo_cache.get("destination") if isinstance(geo_cache, dict) else None

        if slots.get("origin_address") and not _entry_ready(origin_entry):
            if self._looks_like_poi(slots.get("origin_address")):
                plan_items.append({
                    "tool": "amap__maps_text_search",
                    "args": self._build_text_args(slots.get("origin_address"), slots.get("origin_city")),
                    "priority": 6.2,
                    "metadata": {"slot_key": "origin", "type": "poi_text"}
                })
            plan_items.append({
                "tool": "amap__maps_geo",
                "args": self._build_geo_args(slots.get("origin_address"), slots.get("origin_city")),
                "priority": 6.0,
                "metadata": {"slot_key": "origin", "type": "geo"}
            })

        if slots.get("destination_address") and not _entry_ready(destination_entry):
            if self._looks_like_poi(slots.get("destination_address")):
                plan_items.append({
                    "tool": "amap__maps_text_search",
                    "args": self._build_text_args(slots.get("destination_address"), slots.get("destination_city")),
                    "priority": 6.2,
                    "metadata": {"slot_key": "destination", "type": "poi_text"}
                })
            plan_items.append({
                "tool": "amap__maps_geo",
                "args": self._build_geo_args(slots.get("destination_address"), slots.get("destination_city")),
                "priority": 6.0,
                "metadata": {"slot_key": "destination", "type": "geo"}
            })

        for item in plan_items:
            item.setdefault("metadata", {})
            item["metadata"].setdefault("source", "subgraph:location")
        return plan_items

    @staticmethod
    def _looks_like_poi(text: Any) -> bool:
        if not text:
            return False
        sample = str(text)
        suffixes = _poi_suffixes()
        return any(sample.endswith(suf) for suf in suffixes) or len(sample) <= 10

    @staticmethod
    def _build_text_args(address: str, city: Any) -> Dict[str, Any]:
        args: Dict[str, Any] = {"keywords": address}
        if city:
            normalized = str(city).strip()
            if normalized.endswith("市") and len(normalized) > 1:
                normalized = normalized[:-1]
            if normalized:
                args["city"] = normalized
                args["citylimit"] = True
        else:
            args["citylimit"] = False
        return args

    @staticmethod
    def _build_geo_args(address: str, city: Any) -> Dict[str, Any]:
        args: Dict[str, Any] = {"address": address}
        if city:
            normalized = str(city).strip()
            if normalized.endswith("市") and len(normalized) > 1:
                normalized = normalized[:-1]
            if normalized:
                args["city"] = normalized
        return args
