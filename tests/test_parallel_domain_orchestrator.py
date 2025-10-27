import asyncio
import unittest

from src.graph.domain_orchestrator import ParallelDomainOrchestrator
from src.graph.task_factories import build_plan_supervisor_task, build_transit_task
from src.graph.task_types import TaskBuildContext
from src.plan_manager import PlanManager


class DummyMCPManager:
    def __init__(self):
        self.calls = []

    async def call_tool(self, namespace, name, args):
        self.calls.append((namespace, name, args))
        return {"success": True, "result": {}}


class DummyToolRuntime:
    def __init__(self):
        self.calls = []

    async def post_process(self, tool_name, args, raw, session_ctx, metadata):
        self.calls.append((tool_name, args, raw, metadata))
        # mimic successful post-processing response
        return {"success": True, "result": raw.get("result", {}) if isinstance(raw, dict) else {}}


class ParallelDomainOrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.mcp_manager = DummyMCPManager()
        self.tool_runtime = DummyToolRuntime()
        self.plan_manager = PlanManager()
        self.orchestrator = ParallelDomainOrchestrator(self.mcp_manager, self.tool_runtime, self.plan_manager)

    def test_tickets_task_skips_without_station_codes(self):
        analysis = {"slots": {"target_date": "2025-10-15"}}
        session_ctx = {"station_codes": {}, "geo_cache": {}}
        task = self.orchestrator._build_tickets_task(analysis, session_ctx)
        self.assertIsNone(task)
        self.assertEqual(self.mcp_manager.calls, [])

    def test_tickets_task_uses_geo_candidates_for_origin(self):
        analysis = {
            "slots": {
                "target_date": "2025-10-15",
                "origin": "河南日报报业大厦",
                "destination": "曲阜三孔景区",
                "destination_city": "曲阜",
            }
        }
        session_ctx = {
            "station_codes": {
                "郑州": "ZZF",
                "郑州市": "ZZF",
                "曲阜": "QFK",
                "曲阜市": "QFK",
            },
            "geo_cache": {
                "origin": {
                    "city": "郑州市",
                    "name": "河南日报报业集团",
                },
                "destination": {
                    "city": "曲阜市",
                    "name": "曲阜三孔景区",
                },
                "河南日报报业集团": {
                    "city": "郑州市",
                    "name": "河南日报报业集团",
                    "address": "农业路东28号",
                },
            },
            "tickets_state": {},
        }

        task_coro = self.orchestrator._build_tickets_task(analysis, session_ctx)
        self.assertIsNotNone(task_coro)

        result = asyncio.run(task_coro)
        self.assertEqual(result.status, self.orchestrator.STATUS_SUCCEEDED)
        self.assertTrue(any(call[2]["fromStation"] == "ZZF" for call in self.mcp_manager.calls))
        self.assertTrue(any(call[2]["toStation"] == "QFK" for call in self.mcp_manager.calls))
        self.assertIn("last_success", result.session_patch.get("tickets_state", {}))

    def test_plan_supervisor_executes_pending_plan_item(self):
        dummy_plan_manager = PlanManager()

        class _DummyMCP(DummyMCPManager):
            async def call_tool(self, namespace, name, args):
                await super().call_tool(namespace, name, args)
                return {"success": True, "result": {"location": "113.0,34.0"}}

        class _DummyRuntime(DummyToolRuntime):
            async def post_process(self, tool_name, args, raw, session_ctx, metadata):
                session_ctx.setdefault("geo_cache", {})[metadata.get("slot_key", "origin")] = {
                    "location": raw["result"]["location"]
                }
                return {"success": True, "result": raw["result"]}

        mcp = _DummyMCP()
        runtime = _DummyRuntime()

        plan_item = {
            "tool": "amap__maps_geo",
            "args": {"address": "郑州"},
            "status": dummy_plan_manager.STATUS_PENDING,
            "priority": 5.0,
            "metadata": {"type": "geo", "slot_key": "origin"},
        }

        ctx = TaskBuildContext(
            name="geo_plan",
            analysis={},
            session_ctx={"geo_cache": {}},
            plan_snapshot=[plan_item],
            static_config={
                "plan_types": ["geo"],
                "tools": ["amap__maps_geo"],
                "session_keys": ["geo_cache"],
                "log_label": "地理定位",
            },
            runtime_config={},
            mcp_manager=mcp,
            tool_runtime=runtime,
            plan_manager=dummy_plan_manager,
        )

        task = build_plan_supervisor_task(ctx)
        self.assertIsNotNone(task)
        result = asyncio.run(task)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(len(mcp.calls), 1)
        self.assertIn("geo_cache", result.session_patch)

    def test_transit_task_skips_cross_city_query(self):
        analysis = {
            "original_query": "从郑州到曲阜坐公交怎么走",
            "features": ["公交出行"],
            "slots": {
                "origin_city": "郑州",
                "destination_city": "曲阜",
            },
        }
        session_ctx = {
            "geo_cache": {
                "origin": {"location": "113.696194,34.787462", "city": "郑州市"},
                "destination": {"location": "116.994196,35.608196", "city": "曲阜市"},
            }
        }
        ctx = TaskBuildContext(
            name="transit",
            analysis=analysis,
            session_ctx=session_ctx,
            plan_snapshot=[],
            static_config={
                "feature_keywords": ["公交", "地铁"],
                "category_hints": ["route", "travel_itinerary", "transit"],
                "tool": "amap__maps_direction_transit_integrated",
            },
            runtime_config={},
            mcp_manager=self.mcp_manager,
            tool_runtime=self.tool_runtime,
            plan_manager=self.plan_manager,
        )

        task = build_transit_task(ctx)
        self.assertIsNone(task)
        notes = session_ctx.get("transit_notes", [])
        self.assertTrue(any("跨城市公交规划已跳过" in note for note in notes))

    def test_transit_plan_requires_geo_slots_condition(self):
        spec = self.orchestrator._get_task_spec("transit_plan")
        self.assertIsNotNone(spec)
        plan = [
            {
                "tool": "amap__maps_direction_transit_integrated",
                "args": {
                    "origin": "113.696194,34.787462",
                    "destination": "116.994196,35.608196",
                },
                "status": self.plan_manager.STATUS_PENDING,
                "metadata": {"type": "transit"},
            }
        ]
        analysis = {}

        should_run, reason = self.orchestrator._should_run_subgraph(spec, plan, analysis, {"geo_cache": {}})
        self.assertFalse(should_run)
        self.assertEqual(reason, "等待起终点坐标解析完成")

        session_ctx = {
            "geo_cache": {
                "origin": {"location": "113.696194,34.787462"},
                "destination": {"location": "116.994196,35.608196"},
            }
        }
        should_run, reason = self.orchestrator._should_run_subgraph(spec, plan, analysis, session_ctx)
        self.assertTrue(should_run)
        self.assertIsNone(reason)


if __name__ == "__main__":
    unittest.main()
