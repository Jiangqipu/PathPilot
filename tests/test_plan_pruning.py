import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(__file__)))

from src.langgraph_app import LangGraphApp, PLAN_STATUS_PENDING, PLAN_STATUS_COMPLETED


def _build_app(detail_cache=None, last_query="酒店查询", top_n=2):
    app = object.__new__(LangGraphApp)
    app.session_context = {
        "detail_cache": detail_cache or {},
        "station_codes": {},
        "geo_cache": {},
    }
    app.last_query = last_query
    app.prefetch_cfg = {"detail": {"top_n": top_n}}
    return app


def test_prune_skips_cached_detail_items():
    app = _build_app(detail_cache={"B01": {"id": "B01"}})
    plan = [
        {"tool": "amap__maps_search_detail", "args": {"id": "B01"}, "status": PLAN_STATUS_PENDING},
        {"tool": "amap__maps_search_detail", "args": {"id": "B02"}, "status": PLAN_STATUS_PENDING},
    ]

    pruned = LangGraphApp._prune_plan_with_context(app, plan)

    assert len(pruned) == 1
    assert pruned[0]["args"]["id"] == "B02"


def test_prune_retains_new_detail_when_no_cache():
    app = _build_app(detail_cache={})
    plan = [
        {"tool": "amap__maps_search_detail", "args": {"id": "B03"}, "status": PLAN_STATUS_PENDING},
    ]

    pruned = LangGraphApp._prune_plan_with_context(app, plan)

    assert pruned and pruned[0]["args"]["id"] == "B03"


def test_prune_removes_detail_after_successful_execution():
    app = _build_app(detail_cache={})
    plan = [
        {"tool": "amap__maps_search_detail", "args": {"id": "B05"}, "status": PLAN_STATUS_COMPLETED},
        {"tool": "amap__maps_search_detail", "args": {"id": "B06"}, "status": PLAN_STATUS_PENDING},
    ]

    pruned = LangGraphApp._prune_plan_with_context(app, plan)

    # Only the pending item should be considered, but since there is already a
    # successful detail entry, no pending detail should remain.
    assert not pruned
def test_prune_respects_detail_limit():
    app = _build_app(detail_cache={}, top_n=2)
    plan = [
        {"tool": "amap__maps_search_detail", "args": {"id": "B10"}, "status": PLAN_STATUS_PENDING},
        {"tool": "amap__maps_search_detail", "args": {"id": "B11"}, "status": PLAN_STATUS_PENDING},
        {"tool": "amap__maps_search_detail", "args": {"id": "B12"}, "status": PLAN_STATUS_PENDING},
    ]

    pruned = LangGraphApp._prune_plan_with_context(app, plan)

    assert len(pruned) == 2
    ids = {item["args"]["id"] for item in pruned}
    assert ids == {"B10", "B11"}
