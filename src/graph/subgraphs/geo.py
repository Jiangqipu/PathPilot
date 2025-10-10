from __future__ import annotations
from typing import Any, Dict, TypedDict, Optional
from langgraph.graph import StateGraph, END

class GeoState(TypedDict):
    args: Dict[str, Any]
    session_ctx: Dict[str, Any]
    result: Optional[Dict[str, Any]]

class GeoSubgraph:
    def __init__(self, mcp_manager, runtime):
        self.mcp = mcp_manager
        self.runtime = runtime
        self.graph = self._build()

    def _build(self):
        g = StateGraph(GeoState)
        g.add_node("geo_or_text", self.geo_or_text)
        g.add_node("finalize", self.finalize)
        g.set_entry_point("geo_or_text")
        g.add_edge("geo_or_text", "finalize")
        return g.compile()

    async def geo_or_text(self, state: GeoState, _config) -> Dict[str, Any]:
        args = dict(state.get(args) or {})
        address = args.get(address) or 
        tool = amap__maps_geo
        if not address or len(str(address)) <= 10:
            # 简短/名称型，先走文本搜索
            tool = amap__maps_text_search
            args = {keywords: address or args.get(keywords), city: args.get(city), citylimit: bool(args.get(city))}
        raw = await self.mcp.call_tool(amap, tool.split(__,1)[1], args)
        merged = await self.runtime.post_process(tool, args, raw, state.get(session_ctx) or {}, {})
        return {result: merged}

    async def finalize(self, state: GeoState, _config) -> Dict[str, Any]:
        return {}
