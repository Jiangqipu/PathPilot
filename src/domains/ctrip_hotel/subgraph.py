from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

HOTEL_TRIGGERS = ['酒店', '住宿', '宾馆', '旅馆', '民宿', 'hotel', 'accommodation']

class CtripHotelSubgraph(PlanProvider):
    name = "ctrip_hotel"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        q = (analysis or {}).get('original_query', '') if isinstance(analysis, dict) else ''
        features = (analysis or {}).get('features', []) if isinstance(analysis, dict) else []
        slots = (analysis or {}).get('slots', {}) if isinstance(analysis, dict) else {}
        
        # 检查查询中是否包含酒店相关关键词
        query_hit = any(keyword in q.lower() for keyword in HOTEL_TRIGGERS)
        
        # 检查特征中是否包含酒店相关关键词
        feature_hit = any(
            isinstance(f, str) and any(keyword in f.lower() for keyword in HOTEL_TRIGGERS) 
            for f in (features or [])
        )
        
        # 检查槽位中是否有酒店相关信息
        slot_hit = any(
            key in slots and slots[key] is not None 
            for key in ['hotel_target', 'accommodation', 'hotel_name', 'hotel_city']
        )
        
        if query_hit or feature_hit or slot_hit:
            return 0.85, 'ctrip-hotel-demand'
        return 0.0, 'no-hotel'

    def requires(self) -> Set[str]:
        return {'geo'}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        """计划项由模板驱动生成，此处保留兼容性入口。"""
        return []


