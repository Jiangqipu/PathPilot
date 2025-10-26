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


def test_store_mode_puts_event(tmp_path):
    log_path = tmp_path / "telemetry.json"

    class StubStore:
        def __init__(self) -> None:
            self.calls = []

        def put_item(self, namespace, key, value, index=None, ttl=None, headers=None, params=None):
            self.calls.append((namespace, key, value, index))

    class StubClient:
        def __init__(self, store: StubStore) -> None:
            self.store = store

    store = StubStore()
    recorder = TelemetryRecorder(path=log_path, sdk_client_factory=lambda: StubClient(store))
    recorder.sdk_config.update(
        {
            "enabled": True,
            "mode": "store",
            "namespace": ["unit", "telemetry"],
            "index_fields": ["event.type"],
            "environment": "test",
        }
    )

    recorder.record_plan("conv-store", [{"tool": "demo"}])

    assert store.calls, "store.put_item should be invoked once"
    namespace, key, value, index = store.calls[0]
    assert namespace == ["unit", "telemetry"]
    assert "plan_created" in key
    assert value["event"]["type"] == "plan_created"
    assert value["environment"] == "test"


def test_record_model_decision(tmp_path):
    log_path = tmp_path / "telemetry.json"
    recorder = TelemetryRecorder(path=log_path)
    recorder.record_model_decision(
        "conv-2",
        {"applied": True, "previous": "deepseek-chat", "current": "deepseek-reasoner"},
    )
    stored = json.loads(log_path.read_text(encoding="utf-8"))
    assert "model_decisions" in stored
    assert stored["model_decisions"][0]["detail"]["current"] == "deepseek-reasoner"
