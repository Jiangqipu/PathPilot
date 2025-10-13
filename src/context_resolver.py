from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

_CITY_SUFFIXES: Tuple[str, ...] = ("市", "县", "区", "州", "盟", "旗")


class ContextResolver:
    """Context-aware slot completion and normalization without static mappings."""

    def _norm_city(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        s = str(name).strip()
        if not s:
            return None
        if s.endswith('市') and len(s) > 1:
            s = s[:-1]
        return s or None

    def _extract_city_from_text(self, text: Optional[str]) -> Optional[str]:
        if not text:
            return None
        cleaned = str(text)
        match = re.search(r'([一-龥]{2,6}(?:市|县|区|州|盟|旗))', cleaned)
        if match:
            return self._norm_city(match.group(1))
        return None

    def _inherit_weather_city(self, slots: Dict[str, Any], session_context: Dict[str, Any]) -> None:
        city = slots.get('city')
        if city:
            slots['city'] = self._norm_city(city)
            return
        if isinstance(session_context, dict):
            lwc = session_context.get('last_weather_city')
            if lwc:
                slots['city'] = self._norm_city(lwc)

    def _inherit_geo_city(self, slots: Dict[str, Any], session_context: Dict[str, Any]) -> None:
        geo_cache = session_context.get('geo_cache', {}) if isinstance(session_context, dict) else {}

        for slot_key in ('origin', 'destination'):
            city_key = f'{slot_key}_city'
            if slots.get(city_key):
                slots[city_key] = self._norm_city(slots[city_key])
                continue

            entry = geo_cache.get(slot_key) if isinstance(geo_cache, dict) else None
            candidate_city = None
            if isinstance(entry, dict):
                candidate_city = entry.get('city')
                raw = entry.get('raw')
                if not candidate_city and isinstance(raw, dict):
                    candidate_city = raw.get('city') or raw.get('district') or raw.get('adname') or raw.get('pname')
                if not candidate_city and isinstance(entry.get('address'), str):
                    candidate_city = self._extract_city_from_text(entry['address'])
                if not candidate_city and isinstance(entry.get('name'), str):
                    candidate_city = self._extract_city_from_text(entry['name'])
            if not candidate_city:
                address_field = slots.get(f'{slot_key}_address')
                if not address_field and slot_key == 'origin':
                    address_field = slots.get('query')
                candidate_city = self._extract_city_from_text(address_field)
            if candidate_city:
                slots[city_key] = self._norm_city(candidate_city)

    def _prepare_tickets_cities(self, slots: Dict[str, Any]) -> None:
        for key in ('origin_city', 'destination_city'):
            normalized = self._norm_city(slots.get(key))
            if normalized:
                slots[key] = normalized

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
