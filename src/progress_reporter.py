from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ProgressEvent:
    """结构化的阶段事件，供前端或日志消费。"""

    stage: str
    label: str
    status: str
    summary: str
    detail: Dict[str, Any] = field(default_factory=dict)
    order: int = 0
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "stage": self.stage,
            "label": self.label,
            "status": self.status,
            "summary": self.summary,
            "detail": self.detail,
            "order": self.order,
            "timestamp": self.timestamp,
        }
        return payload


class ProgressReporter:
    """统一维护阶段性进度，支持多通道输出。"""

    DEFAULT_STAGES = [
        {"id": "query_received", "label": "收到请求"},
        {"id": "intent_analysis", "label": "意图剖析"},
        {"id": "plan_ready", "label": "计划编排"},
        {"id": "plan_critique", "label": "计划审校"},
        {"id": "tool_execution", "label": "并行调用"},
        {"id": "validation", "label": "结果审核"},
        {"id": "finalizing", "label": "生成答复"},
        {"id": "completed", "label": "处理结束"},
    ]

    def __init__(self, stage_config: Optional[Dict[str, Any]] = None) -> None:
        config = stage_config or {}
        stages = config.get("stages") or self.DEFAULT_STAGES
        self._stage_labels = {entry["id"]: entry.get("label", entry["id"]) for entry in stages if "id" in entry}
        self._metadata: Dict[str, Any] = {}
        self._events: List[ProgressEvent] = []
        self._counter = 0

    def reset(self, query: str = "") -> None:
        self._metadata = {
            "query": query,
            "started_at": time.time(),
        }
        self._events = []
        self._counter = 0

    def record(
        self,
        stage: str,
        summary: str,
        status: str = "in_progress",
        detail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self._counter += 1
        label = self._stage_labels.get(stage, stage)
        detail_payload = detail or {}
        event = ProgressEvent(
            stage=stage,
            label=label,
            status=status,
            summary=summary,
            detail=detail_payload,
            order=self._counter,
        )
        self._events.append(event)
        return event.to_dict()

    def snapshot(self) -> Dict[str, Any]:
        return {
            "meta": dict(self._metadata),
            "events": [evt.to_dict() for evt in self._events],
        }

    @property
    def events(self) -> List[Dict[str, Any]]:
        return [evt.to_dict() for evt in self._events]

    def stage_label(self, stage: str) -> str:
        return self._stage_labels.get(stage, stage)
