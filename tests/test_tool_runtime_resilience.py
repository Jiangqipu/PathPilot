import json
import time

import pytest

from src.telemetry import TelemetryRecorder
from src.tool_runtime_coordinator import ToolRuntimeCoordinator


class DummyMCP:
    pass


def test_prepare_invocation_resilience_hold(tmp_path, monkeypatch):
    telemetry_path = tmp_path / "telemetry.json"
    recorder = TelemetryRecorder(path=telemetry_path)

    # 模拟多次失败
    for _ in range(4):
        recorder.record_execution([
            {
                "tool": "demo__flaky",
                "success": False,
                "error_type": "API_FAILURE",
                "response_time": 1.0,
                "timestamp": "2025-10-26T12:00:00Z",
            }
        ])

    config = {
        "general": {
            "cooldown_seconds": 0,
            "resilience": {
                "enabled": True,
                "window": 5,
                "threshold": 0.6,
                "min_failures": 3,
                "cooldown": 120,
            },
        },
        "tools": {},
    }
    config_path = tmp_path / "policy.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    coordinator = ToolRuntimeCoordinator(
        DummyMCP(),
        config_path=config_path,
        telemetry_recorder=recorder,
    )

    frozen = time.time()
    monkeypatch.setattr("time.time", lambda: frozen)

    args, preflight = coordinator.prepare_invocation("demo__flaky", {}, {})
    assert preflight is not None
    assert preflight["error_type"] == "RESILIENCE_HOLD"
    assert preflight["success"] is False
    assert preflight["cooldown"] == 120

    # 第二次调用应直接命中冷却期
    args, preflight = coordinator.prepare_invocation("demo__flaky", {}, {})
    assert preflight is not None
    assert preflight["error_type"] == "RESILIENCE_HOLD"
    assert preflight["success"] is False
    assert preflight["cooldown"] == 120
