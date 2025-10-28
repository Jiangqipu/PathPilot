import json

import pytest

from src.tool_runtime_coordinator import ToolRuntimeCoordinator


class DummyMCP:
    pass


class StubTelemetry:
    def __init__(self):
        self.calls = []

    def record_city_alias(self, **payload):
        self.calls.append(payload)

    def failure_stats(self, tool_name, window=10):
        return {"total": 0, "failures": 0, "failure_ratio": 0.0, "error_breakdown": {}}


def _make_coordinator(tmp_path, config=None, telemetry=None):
    payload = config or {"general": {}, "tools": {}}
    policy_path = tmp_path / "tool_policy.json"
    policy_path.write_text(json.dumps(payload), encoding="utf-8")
    return ToolRuntimeCoordinator(DummyMCP(), config_path=policy_path, telemetry_recorder=telemetry)


def test_normalize_city_registers_alias_variants(tmp_path):
    coordinator = _make_coordinator(tmp_path)
    session = {}

    canonical = coordinator.normalize_city_value("曲阜市", session)

    assert canonical == "曲阜"
    aliases = session.get("city_aliases", {})
    assert aliases["曲阜市"] == "曲阜"
    assert aliases["曲阜"] == "曲阜"
    assert coordinator._city_alias_cache["曲阜市"] == "曲阜"
    assert coordinator._city_alias_cache["曲阜"] == "曲阜"


def test_normalize_city_handles_ascii_suffix(tmp_path):
    coordinator = _make_coordinator(tmp_path)
    session = {}

    canonical = coordinator.normalize_city_value("New York City", session)

    assert canonical == "newyork"
    aliases = session.get("city_aliases", {})
    assert aliases["newyorkcity"] == "newyork"
    assert aliases["newyork"] == "newyork"


def test_normalize_city_respects_session_override(tmp_path):
    coordinator = _make_coordinator(tmp_path)
    session = {"city_aliases": {"郑州市": "郑州-override"}}

    canonical = coordinator.normalize_city_value("郑州市", session)

    assert canonical == "郑州-override"
    assert coordinator._city_alias_cache["郑州市"] == "郑州-override"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("香港特别行政区", "香港"),
        ("延吉市区", "延吉"),
        ("深圳市", "深圳"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_city_handles_special_suffixes(raw, expected, tmp_path):
    coordinator = _make_coordinator(tmp_path)
    session = {}

    canonical = coordinator.normalize_city_value(raw, session)

    assert canonical == expected


def test_normalize_city_triggers_telemetry(tmp_path):
    telemetry = StubTelemetry()
    coordinator = _make_coordinator(tmp_path, telemetry=telemetry)
    coordinator.normalize_city_value("郑州市", {})

    assert telemetry.calls, "city alias telemetry should be recorded"
    recorded_aliases = {entry["alias"] for entry in telemetry.calls}
    assert "郑州" in recorded_aliases or "郑州市" in recorded_aliases
    scopes = {entry["scope"] for entry in telemetry.calls}
    assert scopes == {"session"}
    root_aliases = {entry.get("root_alias") for entry in telemetry.calls}
    assert "郑州市" in root_aliases
