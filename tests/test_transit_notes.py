import os
import sys
import json

sys.path.append(os.path.dirname(os.path.dirname(__file__)))

from src.langgraph_app import LangGraphApp


def _make_app():
    app = object.__new__(LangGraphApp)
    return app


def test_append_transit_notes_appends_when_present():
    app = _make_app()
    response = "原始回答"
    session_ctx = {"transit_notes": ["跨城市公交规划已跳过：郑州 → 曲阜"]}
    result = LangGraphApp._append_transit_notes(app, response, session_ctx)
    assert "🚧 公交提醒" in result
    assert "跨城市公交规划已跳过：郑州 → 曲阜" in result


def test_append_transit_notes_ignores_empty():
    app = _make_app()
    response = "原始回答"
    session_ctx = {"transit_notes": []}
    result = LangGraphApp._append_transit_notes(app, response, session_ctx)
    assert result == response


async def _run_transit_guard(app: LangGraphApp):
    plan_snapshot = []
    tool_call = {
        "id": "call-1",
        "name": "amap__maps_direction_transit_integrated",
        "args": {
            "origin": "113.696194,34.787462",
            "destination": "116.994196,35.608196",
            "city": "郑州",
            "cityd": "曲阜",
        },
    }
    return await app._execute_single_tool(tool_call, plan_snapshot)


def test_cross_city_guard_appends_transit_note():
    app = object.__new__(LangGraphApp)
    app.session_context = {
        "geo_cache": {
            "origin": {"location": "113.696194,34.787462", "city": "郑州"},
            "destination": {"location": "116.994196,35.608196", "city": "济宁"},
        }
    }
    app.prefetch_cfg = {
        "direction": {
            "cross_city_guard": {
                "enabled": True,
                "per_mode": {"transit": 120},
                "modes": ["transit"],
                "mode_enabled": {"transit": True},
            }
        }
    }
    app.tool_runtime = type("StubToolRuntime", (), {"is_disabled": lambda self, name: False})()
    app.runtime_tool_cache = {}
    app._lookup_plan_metadata = LangGraphApp._lookup_plan_metadata.__get__(app, LangGraphApp)  # type: ignore
    app._create_tool_signature = LangGraphApp._create_tool_signature.__get__(app, LangGraphApp)  # type: ignore
    import asyncio
    log_entry, tool_msg = asyncio.run(_run_transit_guard(app))
    payload = json.loads(tool_msg.content)
    assert payload["error_type"] == "CROSS_CITY_DISTANCE_BLOCKED"
    notes = app.session_context.get("transit_notes", [])
    assert any("跨城市公交规划已跳过" in note for note in notes)
