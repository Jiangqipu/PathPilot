import asyncio
import pytest

from src.tool_runtime_coordinator import ToolRuntimeCoordinator


class DummyMCP:
    async def call_tool(self, *args, **kwargs):  # pragma: no cover - not used directly
        raise RuntimeError("not implemented")


def build_coordinator() -> ToolRuntimeCoordinator:
    return ToolRuntimeCoordinator(DummyMCP())


def _soft_match_result():
    primary = {
        "id": "poi-1",
        "name": "曲阜三孔景区",
        "location": "116.994196,35.608196",
        "city": "济宁",
        "formatted_address": "山东省济宁市曲阜市明故城",
        "confidence": 0.85,
        "source": "structured_filter",
    }
    return {
        "success": True,
        "result": {"results": [primary]},
        "fallback_source": "structured_filter",
    }


def test_geo_validation_soft_city_match():
    coord = build_coordinator()
    tool_args = {"city": "曲阜"}
    plan_metadata = {}
    result = _soft_match_result()

    validated = coord._validate_geo_result_with_common_sense(tool_args, plan_metadata, result, {})

    assert validated["success"] is True
    meta = validated.get("attachments", {}).get("geo_validation", {})
    assert meta.get("city_match") == "soft"
    assert meta.get("expected_city") == "曲阜"
    assert meta.get("candidate_city") == "济宁"


def test_context_store_geo_result_soft_match():
    coord = build_coordinator()
    tool_args = {"city": "曲阜"}
    plan_metadata = {"slot_key": "destination"}
    result = _soft_match_result()
    # 预先标记软匹配
    result.setdefault("attachments", {}).setdefault("geo_validation", {}).update(
        {"city_match": "soft", "expected_city": "曲阜", "candidate_city": "济宁"}
    )

    session = {"geo_cache": {}}
    coord._context_store_geo_result("amap__maps_geo", tool_args, result, session, plan_metadata)

    entry = session["geo_cache"].get("destination")
    assert entry is not None
    assert entry.get("quality") == "medium"
    assert entry.get("source") == "structured_filter"
    assert entry.get("confidence") <= 0.6
    assert entry.get("confidence") >= 0.4


def test_detail_matches_expectation_address_match():
    coord = build_coordinator()
    tool_args = {"address": "河南日报报业大厦", "city": "郑州"}
    expectation = coord._collect_geo_expectation(tool_args, {}, tool_args["address"])
    detail_entry = {
        "name": "河南日报报业集团",
        "formatted_address": "河南省郑州市金水区农业路东28号",
        "city": "郑州",
    }
    match, context = coord._detail_matches_expectation(detail_entry, detail_entry, expectation)
    assert match is True
    assert context.get("address_match") is False
    assert any(reason.startswith("token:") for reason in context.get("reasons", []))


def test_fallback_geo_on_api_failure(monkeypatch):
    coord = build_coordinator()

    async def fake_structured(args, expectation, profile):
        return {
            "status": "matched",
            "candidate": {
                "id": "poi-1",
                "name": "河南日报报业集团",
                "location": "113.66038,34.76728",
                "address": "农业路东28号",
                "city": "郑州",
                "confidence": 0.9,
                "detail_entry": {
                    "name": "河南日报报业集团",
                    "location": "113.66038,34.76728",
                    "formatted_address": "河南省郑州市金水区农业路东28号",
                    "city": "郑州",
                },
                "match_context": {
                    "city_match": True,
                    "reasons": ["city_match", "address_match"],
                },
            },
            "strategy": "structured_filter",
            "reason": "STRUCTURED_FILTER_MATCH",
        }

    monkeypatch.setattr(coord, "_structured_geo_filter", fake_structured)

    tool_args = {"address": "河南日报报业大厦", "city": "郑州"}
    plan_metadata = {}
    result = {"success": False, "error_type": "API_FAILURE", "error": "API 调用失败"}

    updated = asyncio.run(coord._fallback_geo_common_sense("amap__maps_geo", tool_args, result, plan_metadata))
    assert updated.get("success") is True
    payload = updated.get("result", {})
    assert isinstance(payload, dict)
    entries = payload.get("results")
    assert isinstance(entries, list) and entries
    first = entries[0]
    assert first.get("location") == "113.66038,34.76728"
    assert updated.get("fallback_used") is True
