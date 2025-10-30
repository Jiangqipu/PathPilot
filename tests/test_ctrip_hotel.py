import asyncio
import unittest
from unittest.mock import Mock

from src.domains.ctrip_hotel.subgraph import CtripHotelSubgraph
from src.graph.task_factories import build_ctrip_hotel_task
from src.graph.task_types import TaskBuildContext
from src.plan_manager import PlanManager


class DummyMCPManager:
    def __init__(self):
        self.calls = []

    async def call_tool(self, namespace, name, args):
        self.calls.append((namespace, name, args))
        return {
            "success": True, 
            "result": {
                "hotels": [
                    {
                        "name": "测试酒店",
                        "price": 299,
                        "rating": 4.5,
                        "address": "测试地址"
                    }
                ]
            }
        }


class DummyToolRuntime:
    def __init__(self):
        self.calls = []

    async def post_process(self, tool_name, args, raw, session_ctx, metadata):
        self.calls.append((tool_name, args, raw, metadata))
        return {"success": True, "result": raw.get("result", {})}


class CtripHotelTests(unittest.TestCase):
    def setUp(self):
        self.mcp_manager = DummyMCPManager()
        self.tool_runtime = DummyToolRuntime()
        self.plan_manager = PlanManager()
        self.subgraph = CtripHotelSubgraph()

    def test_can_handle_with_hotel_keywords(self):
        analysis = {
            "original_query": "帮我找一家酒店",
            "features": ["住宿需求"],
            "slots": {}
        }
        state = {}
        
        score, reason = self.subgraph.can_handle(analysis, state)
        self.assertGreater(score, 0.0)
        self.assertIn("ctrip-hotel-demand", reason)

    def test_can_handle_without_hotel_keywords(self):
        analysis = {
            "original_query": "查询天气",
            "features": ["天气查询"],
            "slots": {}
        }
        state = {}
        
        score, reason = self.subgraph.can_handle(analysis, state)
        self.assertEqual(score, 0.0)
        self.assertIn("no-hotel", reason)

    def test_build_ctrip_hotel_task_with_geo_cache(self):
        analysis = {
            "slots": {
                "hotel_city": "北京",
                "checkin_date": "2025-01-20"
            }
        }
        session_ctx = {
            "geo_cache": {
                "destination": {
                    "location": "116.397128,39.916527",
                    "city": "北京市"
                }
            }
        }
        
        ctx = TaskBuildContext(
            name="ctrip_hotel",
            analysis=analysis,
            session_ctx=session_ctx,
            plan_snapshot=[],
            static_config={},
            runtime_config={},
            mcp_manager=self.mcp_manager,
            tool_runtime=self.tool_runtime,
            plan_manager=self.plan_manager,
        )
        
        task = build_ctrip_hotel_task(ctx)
        self.assertIsNotNone(task)
        
        result = asyncio.run(task)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(len(self.mcp_manager.calls), 1)
        self.assertEqual(self.mcp_manager.calls[0][0], "ctrip")
        self.assertEqual(self.mcp_manager.calls[0][1], "hotel_search")

    def test_build_ctrip_hotel_task_without_geo_info(self):
        analysis = {
            "slots": {}
        }
        session_ctx = {
            "geo_cache": {}
        }
        
        ctx = TaskBuildContext(
            name="ctrip_hotel",
            analysis=analysis,
            session_ctx=session_ctx,
            plan_snapshot=[],
            static_config={},
            runtime_config={},
            mcp_manager=self.mcp_manager,
            tool_runtime=self.tool_runtime,
            plan_manager=self.plan_manager,
        )
        
        task = build_ctrip_hotel_task(ctx)
        self.assertIsNone(task)

    def test_build_ctrip_hotel_task_without_hotel_demand(self):
        analysis = {
            "original_query": "查询天气",
            "slots": {}
        }
        session_ctx = {
            "geo_cache": {
                "destination": {
                    "location": "116.397128,39.916527",
                    "city": "北京市"
                }
            }
        }
        
        ctx = TaskBuildContext(
            name="ctrip_hotel",
            analysis=analysis,
            session_ctx=session_ctx,
            plan_snapshot=[],
            static_config={},
            runtime_config={},
            mcp_manager=self.mcp_manager,
            tool_runtime=self.tool_runtime,
            plan_manager=self.plan_manager,
        )
        
        task = build_ctrip_hotel_task(ctx)
        self.assertIsNone(task)


if __name__ == "__main__":
    unittest.main()


