from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional, Tuple


class ContextResolver:
    """Context-aware slot completion and normalization."""

    CONFIG_PATH = os.path.abspath(
        os.path.join(os.path.dirname(__file__), '..', 'config', 'location_normalization.json')
    )

    def __init__(self) -> None:
        self._prefecture_map: Dict[str, str] = {
            '曲阜': '济宁',
        }
        self._poi_city_map: Dict[str, str] = {}
        self._city_aliases: Dict[str, str] = {}
        self._load_config()

    def _load_config(self) -> None:
        if not os.path.exists(self.CONFIG_PATH):
            return
        try:
            with open(self.CONFIG_PATH, 'r', encoding='utf-8') as handle:
                payload = json.load(handle) or {}
        except (OSError, json.JSONDecodeError):
            return
        poi_map = payload.get('poi_city_map')
        if isinstance(poi_map, dict):
            self._poi_city_map = {str(k): str(v) for k, v in poi_map.items() if k and v}
        alias_map = payload.get('city_aliases')
        if isinstance(alias_map, dict):
            normalized: Dict[str, str] = {}
            for raw_key, raw_val in alias_map.items():
                if not raw_key or not raw_val:
                    continue
                normalized[str(raw_key)] = str(raw_val)
            if normalized:
                self._city_aliases = normalized
                self._prefecture_map.update(normalized)

    def _norm_city(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        s = str(name).strip()
        if not s:
            return None
        if s.endswith('市') and len(s) > 1:
            s = s[:-1]
        alias = self._city_aliases.get(s)
        if alias:
            return alias
        return s

    def _map_to_prefecture(self, city: Optional[str]) -> Optional[str]:
        c = self._norm_city(city)
        if not c:
            return None
        return self._prefecture_map.get(c, c)

    def _resolve_city_by_poi(self, text: Optional[str]) -> Optional[str]:
        if not text:
            return None
        cleaned = str(text).strip()
        if not cleaned:
            return None
        if cleaned in self._poi_city_map:
            return self._norm_city(self._poi_city_map[cleaned])
        for key, value in self._poi_city_map.items():
            if key and key in cleaned:
                return self._norm_city(value)
        return None

    def _inherit_weather_city(self, slots: Dict[str, Any], session_context: Dict[str, Any]) -> None:
        if slots.get('city'):
            slots['city'] = self._norm_city(slots.get('city'))
            return
        lwc = session_context.get('last_weather_city')
        if lwc:
            slots['city'] = self._norm_city(lwc)

    def _inherit_geo_city(self, slots: Dict[str, Any], session_context: Dict[str, Any]) -> None:
        for key in ('origin_city', 'destination_city'):
            if slots.get(key):
                slots[key] = self._norm_city(slots.get(key))

        geo_cache = session_context.get('geo_cache', {}) if isinstance(session_context, dict) else {}
        if isinstance(geo_cache, dict):
            if not slots.get('origin_city') and isinstance(geo_cache.get('origin'), dict):
                slots['origin_city'] = self._norm_city(geo_cache['origin'].get('city'))
            if not slots.get('destination_city') and isinstance(geo_cache.get('destination'), dict):
                slots['destination_city'] = self._norm_city(geo_cache['destination'].get('city'))

        if not slots.get('origin_city'):
            origin_hint = self._resolve_city_by_poi(slots.get('origin_address') or slots.get('query'))
            if origin_hint:
                slots['origin_city'] = origin_hint
        if not slots.get('destination_city'):
            dest_hint = self._resolve_city_by_poi(slots.get('destination_address'))
            if dest_hint:
                slots['destination_city'] = dest_hint

    def _prepare_tickets_cities(self, slots: Dict[str, Any]) -> None:
        for key in ('origin_city', 'destination_city'):
            city = slots.get(key)
            mapped = self._map_to_prefecture(city)
            if mapped:
                slots[key] = mapped

    def resolve(self, analysis: Dict[str, Any], session_context_container: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        if not isinstance(analysis, dict):
            return analysis, session_context_container

        slots = analysis.get('slots')
        if not isinstance(slots, dict):
            return analysis, session_context_container

        session_context = session_context_container or {}
        category = analysis.get('category')

        if category == 'weather':
            self._inherit_weather_city(slots, session_context)

        self._inherit_geo_city(slots, session_context)

        maybe_tickets = category in {'tickets', 'travel_itinerary', 'route'} or any(
            k in slots for k in ('date', 'from_station_city', 'to_station_city')
        )
        if maybe_tickets:
            self._prepare_tickets_cities(slots)

        return analysis, session_context_container
