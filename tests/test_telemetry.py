import json

from src.telemetry import TelemetryRecorder


def test_record_plan_critic(tmp_path):
    log_path = tmp_path / "telemetry.json"
    recorder = TelemetryRecorder(path=log_path)

    payload = {
        "plan_changed": True,
        "concurrency_changed": True,
        "max_parallel": {"previous": 8, "current": 6},
        "promoted": ["amap__maps_text_search"],
        "notes": ["示例笔记"],
    }
    recorder.record_plan_critic("conv-1", payload)

    stored = json.loads(log_path.read_text(encoding="utf-8"))
    assert "plan_critic" in stored
    assert len(stored["plan_critic"]) == 1
    entry = stored["plan_critic"][0]
    assert entry["conversation_id"] == "conv-1"
    assert entry["detail"]["max_parallel"]["current"] == 6
