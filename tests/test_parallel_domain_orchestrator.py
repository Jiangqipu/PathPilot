import asyncio
import unittest

from src.graph.domain_orchestrator import ParallelDomainOrchestrator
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


if __name__ == "__main__":
    unittest.main()
