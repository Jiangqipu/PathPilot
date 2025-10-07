from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

class WeatherSubgraph(PlanProvider):
    name = "weather"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        cat = (analysis or {}).get('category')
        if cat == 'weather':
            return 0.95, 'category=weather'
        return 0.0, 'not-weather'

    def requires(self) -> Set[str]:
        return set()

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        # 等价重构阶段：不改变行为，由现有 slot_filler 产出。此处仅作为占位可扩展。
        items: List[Dict[str, Any]] = []
        slots = (analysis or {}).get('slots', {}) if isinstance(analysis, dict) else {}
        city = slots.get('city') or slots.get('location') or slots.get('destination_city')
        if city:
            items.append({
                'tool': 'amap__maps_weather',
                'args': {'city': city},
                'priority': 5.0,
                'metadata': {'type': 'weather', 'source': 'subgraph:weather'}
            })
        return items
