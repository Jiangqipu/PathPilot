from __future__ import annotations
from typing import Any, Dict, TypedDict, Optional
from langgraph.graph import StateGraph, END

class TransitState(TypedDict):
    args: Dict[str, Any]
    session_ctx: Dict[str, Any]
    result: Optional[Dict[str, Any]]

class TransitSubgraph:
    def __init__(self, mcp_manager, runtime):
        self.mcp = mcp_manager
        self.runtime = runtime
        self.graph = self._build()

    def _build(self):
        g = StateGraph(TransitState)
        g.add_node("transit", self.transit)
        g.add_node("finalize", self.finalize)
        g.set_entry_point("transit")
        g.add_edge("transit", "finalize")
        return g.compile()

    async def transit(self, state: TransitState, _config) -> Dict[str, Any]:
        args = dict(state.get(args) or {})
        raw = await self.mcp.call_tool(amap, maps_direction_transit_integrated, args)
        merged = await self.runtime.post_process(amap__maps_direction_transit_integrated, args, raw, state.get(session_ctx) or {}, {})
        return {result: merged}

    async def finalize(self, state: TransitState, _config) -> Dict[str, Any]:
        return {}
