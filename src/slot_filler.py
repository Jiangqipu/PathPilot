from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from src.rules_registry import get_rules_registry

DEFAULT_WEEKDAY_MAP = {
    "周一": 0,
    "周二": 1,
    "周三": 2,
    "周四": 3,
    "周五": 4,
    "周六": 5,
    "周日": 6,
    "周天": 6,
    "星期一": 0,
    "星期二": 1,
    "星期三": 2,
    "星期四": 3,
    "星期五": 4,
    "星期六": 5,
    "星期天": 6,
    "星期日": 6,
}

DEFAULT_RELATIVE_DAY = {
    "今天": 0,
    "明天": 1,
    "后天": 2,
}

STATION_CITY_CACHE_KEY = "_city_cache"


@dataclass
class SlotAnalysis:
    category: str
    slots: Dict[str, Any] = field(default_factory=dict)
    features: List[str] = field(default_factory=list)
    original_query: str = ""


class SlotFiller:
    """Rule-based intent and slot extraction to aid LangGraph planning."""

    def __init__(self) -> None:
        self._rules = get_rules_registry()
        relative_days = self._rules.relative_days()
        weekday_map = self._rules.weekday_map()
        self._relative_days = dict(DEFAULT_RELATIVE_DAY)
        if relative_days:
            self._relative_days.update(relative_days)
        self._weekday_map = dict(DEFAULT_WEEKDAY_MAP)
        if weekday_map:
            self._weekday_map.update(weekday_map)
        transit_keywords = self._rules.transit_triggers()
        self._transit_keywords = transit_keywords if transit_keywords else ("公交", "地铁", "公共交通", "换乘")

    def _hotel_feature_list(self) -> Tuple[str, ...]:
        features = self._rules.hotel_features()
        if features:
            return features
        return ("游泳池", "泳池", "温泉", "亲子", "豪华", "早餐", "健身房", "spa")

    @property
    def transit_keywords(self) -> Tuple[str, ...]:
        return self._transit_keywords

    def _tickets_filter_flags(self) -> Optional[str]:
        defaults = self._rules.plan_defaults().get("tickets", {})
        if isinstance(defaults, dict):
            flags = defaults.get("train_filter_flags")
            if isinstance(flags, str) and flags.strip():
                return flags.strip()
        return None

    def _city_suffixes(self) -> Tuple[str, ...]:
        suffixes = self._rules.city_suffixes()
        return suffixes if suffixes else ("市", "县", "区", "州", "盟", "旗")

    def _looks_like_poi_name(self, text: Optional[str]) -> bool:
        if not text:
            return False
        t = str(text)
        suffixes = self._rules.poi_suffixes() or (
            '站','大厦','集团','酒店','中心','广场','大学','医院','景区','公园','机场','车站','宾馆','公司','科技园',
        )
        return any(t.endswith(s) for s in suffixes) or len(t) <= 10

    def _text_args_for_address(self, address: str, city: Optional[str]) -> Dict[str, Any]:
        args: Dict[str, Any] = {'keywords': address}
        normalized_city = self._sanitize_city_field(city)
        if normalized_city:
            args['city'] = normalized_city; args['citylimit'] = True
        else:
            args['citylimit'] = False
        return args

    def analyze(self, query: str) -> SlotAnalysis:
        query = query.strip()
        lowered = query.lower()

        slots: Dict[str, Any] = {"query": query}
        features: List[str] = []

        for feature in self._hotel_feature_list():
            if feature in query:
                features.append(feature)
        if features:
            slots["amenities"] = features
        # 用户明确表示不需要住宿（配置化词典 + 兜底）
        try:
            no_acc_triggers = self._rules.no_accommodation_triggers() or (
                "不需要住宿", "不用住宿", "不住", "不住店", "不要酒店", "无需酒店", "当天往返", "当日往返", "当天来回", "当日来回"
            )
            if any(isinstance(kw, str) and kw and kw in query for kw in no_acc_triggers):
                slots["no_accommodation"] = True
        except Exception:
            pass

        origin, destination = self._extract_route(query)
        if origin:
            slots["origin_address"] = origin
            slots["origin_city"] = self._extract_city(origin)
        if destination:
            slots["destination_address"] = destination
            slots["destination_city"] = self._extract_city(destination)

        date_info = self._extract_date(query)
        if date_info:
            slots.update(date_info)

        category = self._classify(query, lowered, slots, features)

        # Weather-specific slots
        if category == "weather":
            location = self._extract_weather_location(query)
            if location:
                slots.setdefault("location", location)
                city = self._extract_city(location) or location
                slots.setdefault("city", city)

        # Hotel destination keywords
        if category in {"hotel_search", "travel_itinerary"}:
            hotel_target = self._extract_hotel_target(query, destination)
            if hotel_target:
                slots["hotel_target"] = hotel_target

        return SlotAnalysis(category=category, slots=slots, features=features, original_query=query)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _classify(self, query: str, lowered: str, slots: Dict[str, Any], features: List[str]) -> str:
        if "天气" in query or "气温" in query or "下雨" in query:
            return "weather"
        if any(keyword in query for keyword in ["酒店", "宾馆", "住宿"]):
            if slots.get("origin_address") and slots.get("destination_address"):
                return "travel_itinerary"
            return "hotel_search"
        if slots.get("origin_address") and slots.get("destination_address"):
            return "route"
        if "火车" in query or "高铁" in query or "车票" in query:
            return "tickets"
        return "general"

    def _extract_route(self, query: str) -> tuple[Optional[str], Optional[str]]:
        pattern = re.compile(r"从(?P<origin>[^到]{1,30}?)[\s,，]*到(?P<dest>[\u4e00-\u9fa5A-Za-z0-9\s·——-]{1,50})")
        match = pattern.search(query)
        if not match:
            return None, None
        origin = match.group("origin").strip().rstrip("的")
        destination = match.group("dest").strip().rstrip("的")
        destination = self._refine_destination_phrase(destination)
        return origin or None, destination or None

    def _extract_weather_location(self, query: str) -> Optional[str]:
        match = re.search(r"([\u4e00-\u9fa5]{2,12})(?:的)?天气", query)
        if match:
            location = match.group(1)
            for token in ["今天", "明天", "后天", "本周", "周", "星期"]:
                location = location.replace(token, "")
            location = location.rstrip('的').strip()
            return location or None
        return None

    def _refine_destination_phrase(self, text: Optional[str]) -> Optional[str]:
        if not text:
            return None
        cleaned = text.strip()
        # 去掉"附近"之后的限定词和常见后缀
        if '附近' in cleaned:
            cleaned = cleaned.split('附近', 1)[0]
        cleaned = re.sub(r'(?:的)?(行程|路线|攻略|酒店|住宿|安排)$', '', cleaned)
        cleaned = cleaned.rstrip('的').strip()
        return cleaned or text.strip()

    def _extract_hotel_target(self, query: str, destination: Optional[str]) -> Optional[str]:
        if destination:
            return destination
        match = re.search(r"到(.+?)附近的?", query)
        if match:
            return match.group(1).strip()
        return None

    def _extract_city(self, text: str) -> Optional[str]:
        for suffix in self._city_suffixes():
            match = re.search(rf"([\u4e00-\u9fa5]{{2,6}}{suffix})", text)
            if match:
                return match.group(1)
        return None

    def _extract_date(self, query: str) -> Dict[str, Any]:
        slots: Dict[str, Any] = {}
        today = datetime.today()

        # 明天/后天
        for token, offset in self._relative_days.items():
            if token in query:
                target = today + timedelta(days=offset)
                slots["target_date"] = target.strftime("%Y-%m-%d")
                slots["target_date_text"] = token
                slots["target_weekday"] = target.weekday()
                return slots

        # 周几
        for token, weekday in self._weekday_map.items():
            if token in query:
                days_ahead = (weekday - today.weekday()) % 7
                if days_ahead == 0:
                    days_ahead = 7
                target = today + timedelta(days=days_ahead)
                slots["target_date"] = target.strftime("%Y-%m-%d")
                slots["target_date_text"] = token
                slots["target_weekday"] = weekday
                return slots

        # 显式日期
        match = re.search(r"(?:(\d{1,2})月)?(\d{1,2})日", query)
        if match:
            month_str, day_str = match.groups()
            year = today.year
            month = int(month_str) if month_str else today.month
            day = int(day_str)
            try:
                target = datetime(year, month, day)
            except ValueError:
                return slots
            if target < today:
                target = datetime(year + 1, month, day)
            slots["target_date"] = target.strftime("%Y-%m-%d")
            slots["target_date_text"] = match.group(0)
            slots["target_weekday"] = target.weekday()
        return slots


    # ------------------------------------------------------------------
    # Plan helpers
    # ------------------------------------------------------------------
    def generate_plan(self, analysis: SlotAnalysis, context: Dict[str, Any]) -> List[Dict[str, Any]]:
        category = analysis.category
        slots = analysis.slots
        geo_cache = context.get("geo_cache", {})
        station_codes = context.get("station_codes", {})
        if not isinstance(station_codes, dict):
            station_codes = {}
        else:
            for key in ("origin", "destination"):
                self._coerce_station_slot(station_codes, key)

        plan: List[Dict[str, Any]] = []
        plan_defaults = self._rules.plan_defaults()

        if slots.get('origin_city'):
            sanitized_origin = self._sanitize_city_field(slots['origin_city'])
            if sanitized_origin:
                slots['origin_city'] = sanitized_origin
        if slots.get('destination_city'):
            sanitized_dest = self._sanitize_city_field(slots['destination_city'])
            if sanitized_dest:
                slots['destination_city'] = sanitized_dest

        self._ensure_station_resolution('origin', slots.get('origin_city'), station_codes)
        self._ensure_station_resolution('destination', slots.get('destination_city'), station_codes)

        station_name_candidates: List[str] = []
        if slots.get('origin_city'):
            origin_name = self._normalize_station_name(slots['origin_city'])
            if origin_name:
                station_name_candidates.append(origin_name)
        if slots.get('destination_city'):
            destination_name = self._normalize_station_name(slots['destination_city'])
            if destination_name and destination_name not in station_name_candidates:
                station_name_candidates.append(destination_name)

        if category == 'weather':
            city = slots.get('city') or slots.get('location') or slots.get('destination_city')
            if city:
                weather_cfg = plan_defaults.get('weather') if isinstance(plan_defaults, dict) else {}
                tool = weather_cfg.get('tool') if isinstance(weather_cfg, dict) else None
                priority = weather_cfg.get('priority') if isinstance(weather_cfg, dict) else None
                tool_name = tool if isinstance(tool, str) and tool else 'amap__maps_weather'
                try:
                    priority_value = float(priority)
                except (TypeError, ValueError):
                    priority_value = 5.0
                plan.append(self._plan_item(
                    tool=tool_name,
                    args={'city': city},
                    priority=priority_value,
                    metadata={'type': 'weather'}
                ))
            return plan

        origin_entry = geo_cache.get('origin') if isinstance(geo_cache, dict) else None
        destination_entry = geo_cache.get('destination') if isinstance(geo_cache, dict) else None
        origin_ready = isinstance(origin_entry, dict) and origin_entry.get('location') and origin_entry.get('quality') in (None, 'high', 'medium')
        destination_ready = isinstance(destination_entry, dict) and destination_entry.get('location') and destination_entry.get('quality') in (None, 'high', 'medium')

        if category in {'route', 'travel_itinerary'}:
            origin_city_for_hotel = self._sanitize_city_field(slots.get('origin_city'))
            destination_city_for_hotel = self._sanitize_city_field(slots.get('destination_city'))
            two_distinct_cities = bool(origin_city_for_hotel and destination_city_for_hotel and origin_city_for_hotel != destination_city_for_hotel)
            if (
                category == 'travel_itinerary'
                or any(k in (analysis.original_query or '') for k in ['酒店', '住宿', '宾馆'])
                or bool(analysis.features)
                or two_distinct_cities
            ) and slots.get('destination_address') and not slots.get('no_accommodation'):
                keywords = slots['destination_address']
                if analysis.features:
                    keywords += ' ' + ' '.join(analysis.features)
                keywords += ' 酒店'
                text_args = {'keywords': keywords}
                city_for_search = slots.get('destination_city') or self._extract_city(slots.get('destination_address', ''))
                city_for_search = self._sanitize_city_field(city_for_search)
                if city_for_search:
                    text_args['city'] = city_for_search
                    text_args['citylimit'] = True
                else:
                    text_args['citylimit'] = False
                plan.append(self._plan_item(
                    tool='amap__maps_text_search',
                    args=text_args,
                    priority=4.0,
                    metadata={'type': 'hotel_search'}
                ))

            origin_city = self._sanitize_city_field(slots.get('origin_city'))
            if origin_city and 'origin' not in station_codes:
                plan.append(self._plan_item(
                    tool='12306__get-stations-code-in-city',
                    args={'city': origin_city},
                    priority=3.5,
                    metadata={'slot_key': 'origin', 'type': 'station_code'}
                ))
            destination_city = self._sanitize_city_field(slots.get('destination_city'))
            if destination_city and 'destination' not in station_codes:
                plan.append(self._plan_item(
                    tool='12306__get-stations-code-in-city',
                    args={'city': destination_city},
                    priority=3.5,
                    metadata={'slot_key': 'destination', 'type': 'station_code'}
                ))
            if station_name_candidates:
                normalized_candidates = [self._normalize_station_name(name) for name in station_name_candidates if self._normalize_station_name(name)]
                unresolved_names = [name for name in normalized_candidates if name not in station_codes]
                if unresolved_names and not any(item.get('tool') == '12306__get-station-code-by-names' for item in plan):
                    plan.append(self._plan_item(
                        tool='12306__get-station-code-by-names',
                        args={'stationNames': '|'.join(unresolved_names)},
                        priority=3.1,
                        metadata={'type': 'station_code_by_name', 'source': 'fallback_candidate'}
                    ))

            if not (origin_ready and destination_ready):
                return plan

            prefer_transit = any(kw in (analysis.original_query or '') for kw in self._transit_keywords)
            origin_city_for_route = self._sanitize_city_field(slots.get('origin_city') or self._extract_city(slots.get('origin_address', ''))) or ''
            destination_city_for_route = self._sanitize_city_field(slots.get('destination_city') or self._extract_city(slots.get('destination_address', ''))) or ''
            if prefer_transit:
                plan.append(self._plan_item(
                    tool='amap__maps_direction_transit_integrated',
                    args={
                        'origin': origin_entry.get('location'),
                        'destination': destination_entry.get('location'),
                        'city': origin_city_for_route,
                        'cityd': destination_city_for_route
                    },
                    priority=3.2,
                    metadata={'type': 'transit'}
                ))
            plan.append(self._plan_item(
                tool='amap__maps_direction_driving',
                args={
                    'origin': origin_entry.get('location'),
                    'destination': destination_entry.get('location'),
                },
                priority=3.0,
                metadata={'type': 'route'}
            ))

        if self._can_fetch_tickets(slots, station_codes):
            plan.append(self._plan_item(
                tool='12306__get-tickets',
                args={
                    'date': slots.get('target_date'),
                    'fromStation': station_codes['origin'],
                    'toStation': station_codes['destination'],
                },
                priority=2.5,
                metadata={'type': 'tickets'}
            ))
            flags = self._tickets_filter_flags()
            if flags:
                plan[-1]['args']['trainFilterFlags'] = flags

            return plan

        if category == 'hotel_search':
            if slots.get('no_accommodation'):
                return plan
            keywords = slots.get('hotel_target') or slots.get('destination_address') or analysis.original_query
            if features := analysis.features:
                keywords += ' ' + ' '.join(features)
            text_args = {'keywords': keywords}
            city_for_search = slots.get('destination_city') or self._extract_city(keywords)
            city_for_search = self._sanitize_city_field(city_for_search)
            if city_for_search:
                text_args['city'] = city_for_search
                text_args['citylimit'] = True
            else:
                text_args['citylimit'] = False
            plan.append(self._plan_item(
                tool='amap__maps_text_search',
                args=text_args,
                priority=4.0,
                metadata={'type': 'hotel_search'}
            ))
            return plan

        if category == 'tickets':
            origin_city = self._sanitize_city_field(slots.get('origin_city'))
            if origin_city and 'origin' not in station_codes:
                plan.append(self._plan_item(
                    tool='12306__get-stations-code-in-city',
                    args={'city': origin_city},
                    priority=3.8,
                    metadata={'slot_key': 'origin', 'type': 'station_code'}
                ))
            destination_city = self._sanitize_city_field(slots.get('destination_city'))
            if destination_city and 'destination' not in station_codes:
                plan.append(self._plan_item(
                    tool='12306__get-stations-code-in-city',
                    args={'city': destination_city},
                    priority=3.8,
                    metadata={'slot_key': 'destination', 'type': 'station_code'}
                ))
            normalized_candidates = [self._normalize_station_name(name) for name in station_name_candidates if self._normalize_station_name(name)]
            unresolved_names = [name for name in normalized_candidates if name not in station_codes]
            if unresolved_names and not any(item.get('tool') == '12306__get-station-code-by-names' for item in plan):
                plan.append(self._plan_item(
                    tool='12306__get-station-code-by-names',
                    args={'stationNames': '|'.join(unresolved_names)},
                    priority=3.0,
                    metadata={'type': 'station_code_by_name', 'source': 'fallback_candidate'}
                ))
        if self._can_fetch_tickets(slots, station_codes):
            plan.append(self._plan_item(
                tool='12306__get-tickets',
                args={
                    'date': slots.get('target_date'),
                    'fromStation': station_codes['origin'],
                    'toStation': station_codes['destination'],
                },
                priority=2.8,
                metadata={'type': 'tickets'}
            ))
            flags = self._tickets_filter_flags()
            if flags:
                plan[-1]['args']['trainFilterFlags'] = flags
            return plan

        return plan
    def _sanitize_city_field(self, city: Optional[str]) -> Optional[str]:
        if not city:
            return None
        cleaned = city.strip()
        if cleaned.endswith(('风景区', '景区', '园区', '校区')):
            base_match = re.match(r'([一-龥]{2,4}?)[一-龥]*(?:风景区|景区|园区|校区)$', cleaned)
            if base_match:
                cleaned = base_match.group(1)
            else:
                return None
        if cleaned.endswith('市') and len(cleaned) > 1:
            cleaned = cleaned[:-1]
        return cleaned or None

    def _geo_args(self, address: str, city: Optional[str]) -> Dict[str, Any]:
        args = {"address": address}
        normalized_city = self._sanitize_city_field(city)
        if normalized_city:
            args["city"] = normalized_city
        return args

    def _ensure_station_resolution(self, slot_key: str, city: Optional[str], station_codes: Dict[str, Any]) -> None:
        if not isinstance(station_codes, dict) or not city or station_codes.get(slot_key):
            return
        normalized_city = self._sanitize_city_field(city) or city
        if not normalized_city:
            return
        city_cache = station_codes.get(STATION_CITY_CACHE_KEY, {})
        candidates = city_cache.get(normalized_city)
        if not candidates and normalized_city.endswith('市'):
            candidates = city_cache.get(normalized_city[:-1])
        if not candidates:
            return
        chosen = self._select_cached_station(normalized_city, candidates)
        if not chosen:
            return
        station_codes[slot_key] = chosen.get('station_code') or station_codes.get(slot_key)
        label = chosen.get('station_name')
        if label:
            station_codes.setdefault(f"{slot_key}_station", label)

    def _coerce_station_slot(self, station_codes: Dict[str, Any], slot_key: str) -> None:
        if not isinstance(station_codes, dict) or not slot_key:
            return
        current = station_codes.get(slot_key)
        code = self._extract_station_code(current)
        if not code:
            slot_meta = station_codes.get('_slot_meta')
            if isinstance(slot_meta, dict):
                code = self._extract_station_code(slot_meta.get(slot_key))
        if code:
            station_codes[slot_key] = code

    def _extract_station_code(self, payload: Any) -> Optional[str]:
        if isinstance(payload, str):
            normalized = payload.strip().upper()
            if self._is_station_code(normalized):
                return normalized
            return None
        if isinstance(payload, dict):
            direct = payload.get('station_code') or payload.get('code')
            direct_code = self._extract_station_code(direct)
            if direct_code:
                return direct_code
            for value in payload.values():
                code = self._extract_station_code(value)
                if code:
                    return code
            return None
        if isinstance(payload, list):
            for item in payload:
                code = self._extract_station_code(item)
                if code:
                    return code
        return None

    def _is_station_code(self, value: str) -> bool:
        return bool(re.fullmatch(r"[A-Z0-9]{2,6}", (value or "").strip()))

    def _select_cached_station(self, city: Optional[str], candidates: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not candidates:
            return None
        if city:
            for target in (city, city.rstrip('市')):
                if not target:
                    continue
                exact = next((item for item in candidates if item.get('station_name') == target), None)
                if exact:
                    return exact
            partial = [item for item in candidates if city in (item.get('station_name') or '')]
            if partial:
                return partial[0]
        return candidates[0]

    def _plan_item(self, tool: str, args: Dict[str, Any], priority: float, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        meta = dict(metadata or {})
        meta.setdefault("source", "base")
        item = {
            "tool": tool,
            "args": args,
            "priority": priority,
            "metadata": meta,
        }
        return item

    def _normalize_station_name(self, text: Optional[str]) -> Optional[str]:
        if not text:
            return None
        cleaned = text.strip()
        if not cleaned:
            return None
        sanitized = self._sanitize_city_field(cleaned)
        if sanitized:
            cleaned = sanitized
        suffixes = ('风景区', '景区', '园区', '新区', '开发区', '工业区', '旅游区', *self._city_suffixes(), '站')
        for suffix in suffixes:
            if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
                cleaned = cleaned[:-len(suffix)]
        if len(cleaned) >= 3 and cleaned.endswith('三孔'):
            cleaned = cleaned[:-2]
        return cleaned or None

    def _can_fetch_tickets(self, slots: Dict[str, Any], station_codes: Dict[str, str]) -> bool:
        if not slots.get("target_date"):
            return False
        origin_code = station_codes.get("origin")
        destination_code = station_codes.get("destination")
        return (
            isinstance(origin_code, str)
            and bool(origin_code)
            and isinstance(destination_code, str)
            and bool(destination_code)
        )
