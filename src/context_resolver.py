from __future__ import annotations

from typing import Any, Dict, Optional, Tuple


class ContextResolver:
    """Context-aware slot completion and normalization.

    Responsibilities:
    - Normalize city names (strip the trailing “市”).
    - Inherit last known cities/coords from session_context when slots are missing.
    - Map county-level cities to their prefecture city where needed (e.g., 曲阜→济宁) for tools like 12306 city-level station lookups.
    - Provide lightweight, non-invasive adjustments to the analysis dict.

    This resolver does not re-plan. It focuses on analysis slot consistency so downstream nodes/tools use normalized values.
    """

    def __init__(self) -> None:
        # Minimal built-in mapping for county-level to prefecture city.
        # Extendable in the future via config if needed.
        self._prefecture_map = {
            '曲阜': '济宁',
        }

    def _norm_city(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        s = str(name).strip()
        if not s:
            return None
        if s.endswith('市') and len(s) > 1:
            s = s[:-1]
        return s

    def _map_to_prefecture(self, city: Optional[str]) -> Optional[str]:
        c = self._norm_city(city)
        if not c:
            return None
        return self._prefecture_map.get(c, c)

    def _inherit_weather_city(self, slots: Dict[str, Any], session_context: Dict[str, Any]) -> None:
        if slots.get('city'):
            slots['city'] = self._norm_city(slots.get('city'))
            return
        lwc = session_context.get('last_weather_city')
        if lwc:
            slots['city'] = self._norm_city(lwc)

    def _inherit_geo_city(self, slots: Dict[str, Any], session_context: Dict[str, Any]) -> None:
        # Normalize origin/destination city fields if present.
        for key in ('origin_city', 'destination_city'):
            if slots.get(key):
                slots[key] = self._norm_city(slots.get(key))

        # If cities are still missing but we already have geo_cache with POIs, try to infer.
        geo_cache = session_context.get('geo_cache', {}) if isinstance(session_context, dict) else {}
        if isinstance(geo_cache, dict):
            if not slots.get('origin_city') and isinstance(geo_cache.get('origin'), dict):
                slots['origin_city'] = self._norm_city(geo_cache['origin'].get('city'))
            if not slots.get('destination_city') and isinstance(geo_cache.get('destination'), dict):
                slots['destination_city'] = self._norm_city(geo_cache['destination'].get('city'))

    def _prepare_tickets_cities(self, slots: Dict[str, Any]) -> None:
        # For tickets flows, prefer prefecture-level city for city->station lookup APIs.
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

        # Weather intent: inherit/normalize city.
        if category == 'weather':
            self._inherit_weather_city(slots, session_context)

        # Geo-related: normalize and infer cities from cache.
        self._inherit_geo_city(slots, session_context)

        # Tickets-related: use prefecture-level cities for station lookup.
        # Trigger heuristics: explicit ticket-like categories or the presence of station-related slots.
        maybe_tickets = category in {'tickets', 'travel_itinerary', 'route'} or any(
            k in slots for k in ('date', 'from_station_city', 'to_station_city')
        )
        if maybe_tickets:
            self._prepare_tickets_cities(slots)

        return analysis, session_context_container
