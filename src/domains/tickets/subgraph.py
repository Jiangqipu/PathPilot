from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set
from ..base.subgraph import PlanProvider


class TicketsSubgraph(PlanProvider):
    name = "tickets"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        q = (analysis or {}).get("original_query", "") if isinstance(analysis, dict) else ""
        if any(k in q for k in ["火车", "高铁", "车票", "票"]):
            return 0.7, "keyword-ticket"

        # 槽位触发：存在日期，且具备起终城市或已解析出起终坐标
        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        has_date = bool(slots.get("date") or slots.get("depart_date"))
        origin_city = slots.get("origin_city") or slots.get("city")
        dest_city = slots.get("destination_city")
        sess = (state or {}).get("session_context", {}) if isinstance(state, dict) else {}
        geo_cache = sess.get("geo_cache", {}) if isinstance(sess, dict) else {}
        has_origin_geo = isinstance(geo_cache.get("origin"), dict) and geo_cache["origin"].get("location")
        has_dest_geo = isinstance(geo_cache.get("destination"), dict) and geo_cache["destination"].get("location")

        # 完整槽位：日期 + 起终城市，或已解析出的起终坐标
        if has_date and ((origin_city and dest_city) or (has_origin_geo and has_dest_geo)):
            return 0.65, "slot-signal-ticket"
        # 部分槽位：日期 +（一端城市/坐标已就绪，另一端待补全），给予较低但可见的分数
        if has_date and ((origin_city or dest_city) or (has_origin_geo or has_dest_geo)):
            return 0.58, "partial-slot-ticket"
        return 0.0, "no-ticket-signal"

    def requires(self) -> Set[str]:
        return {"date"}

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        # 等价阶段：仅作为命中提示器，不主动追加计划项（避免与现有 SlotFiller 计划重复）
        return []
