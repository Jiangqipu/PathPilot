from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider

HOTEL_TRIGGERS = ['酒店','住宿','宾馆']

class HotelSubgraph(PlanProvider):
    name = "hotel"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        """判断是否处理酒店搜索需求。支持多种触发方式：
        1. LLM分类为 hotel_search 或 travel_itinerary
        2. 查询中包含酒店相关关键词
        3. 特征中包含酒店相关关键词
        4. 槽位触发：有目的地地址且有酒店特征
        """
        if not isinstance(analysis, dict):
            return 0.0, 'no-hotel'
        
        # 方式1：检查 LLM 分类的 category（优先级最高）
        cat = analysis.get('category')
        if cat in {'hotel_search', 'travel_itinerary'}:
            return 0.85, 'category=hotel_search'
        
        q = analysis.get('original_query', '')
        features = analysis.get('features', [])
        slots = analysis.get('slots', {}) if isinstance(analysis.get('slots'), dict) else {}
        
        # 方式2：检查查询中的关键词
        keyword_hit = isinstance(q, str) and any(k in q for k in HOTEL_TRIGGERS)
        
        # 方式3：检查特征中的关键词
        feature_hit = any(isinstance(f, str) and any(tag in f for tag in HOTEL_TRIGGERS) for f in (features or []))
        
        if keyword_hit or feature_hit:
            return 0.75, 'hotel-demand'
        
        # 方式4：槽位触发 - 有目的地地址且有酒店特征或设施
        has_destination = bool(slots.get('destination_address') or slots.get('hotel_target'))
        has_hotel_features = bool(slots.get('amenities'))
        
        # 检查 features 中是否有酒店相关的特征（如游泳池、温泉等）
        hotel_related_features = [
            '游泳池', '泳池', '温泉', 'spa', '早餐', '健身房', 
            '亲子', '豪华', '五星级', '四星级'
        ]
        has_hotel_related_feature = any(
            isinstance(f, str) and any(hrf in f for hrf in hotel_related_features)
            for f in (features or [])
        )
        
        if has_destination and (has_hotel_features or has_hotel_related_feature):
            return 0.65, 'slot-signal-hotel'
        
        return 0.0, 'no-hotel'

    def requires(self) -> Set[str]:
        return {'geo'}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        return []
