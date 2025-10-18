import time

from src.progress_reporter import ProgressReporter


def test_progress_reporter_records_events_in_order():
    reporter = ProgressReporter(
        {
            "stages": [
                {"id": "stage_a", "label": "阶段A"},
                {"id": "stage_b", "label": "阶段B"},
            ]
        }
    )

    reporter.reset("测试查询")

    evt1 = reporter.record("stage_a", "开始阶段A", detail={"step": 1})
    time.sleep(0.01)
    evt2 = reporter.record("stage_b", "完成阶段B", status="completed", detail={"step": 2})

    assert evt1["order"] == 1
    assert evt2["order"] == 2
    assert evt1["label"] == "阶段A"
    assert evt2["label"] == "阶段B"
    assert evt1["status"] == "in_progress"
    assert evt2["status"] == "completed"

    snapshot = reporter.snapshot()
    assert snapshot["meta"]["query"] == "测试查询"
    assert len(snapshot["events"]) == 2
    assert [e["stage"] for e in snapshot["events"]] == ["stage_a", "stage_b"]


def test_progress_reporter_uses_default_labels_when_missing():
    reporter = ProgressReporter()
    reporter.reset()
    evt = reporter.record("unknown_stage", "测试")

    assert evt["label"] == "unknown_stage"
    assert evt["summary"] == "测试"
