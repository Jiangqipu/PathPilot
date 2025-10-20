from __future__ import annotations

import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List
from datetime import datetime


class TelemetryRecorder:
    """记录工具调用与评估结果，并允许根据历史数据排序工具。"""

    DEFAULT_PATH = Path("logs/telemetry.json")

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or self.DEFAULT_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data: Dict[str, Any] = {
            "tool_usage": {},
            "runs": [],
            "plan_trace": [],
            "parallel_batches": [],
        }
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if isinstance(payload, dict):
                    self.data.update(payload)
            except json.JSONDecodeError:
                pass

    def _flush(self) -> None:
        with self.path.open("w", encoding="utf-8") as handle:
            json.dump(self.data, handle, ensure_ascii=False, indent=2)

    def record_plan(self, conversation_id: str, plan: Iterable[Dict[str, Any]]) -> None:
        plan_list = list(plan)
        run_entry = {
            "conversation_id": conversation_id,
            "timestamp": datetime.utcnow().isoformat(),
            "planned_tools": [item.get("tool") for item in plan_list],
        }
        self.data.setdefault("runs", []).append(run_entry)
        self._flush()

    def record_plan_state(self, conversation_id: str, stage: str, payload: Dict[str, Any]) -> None:
        entry = {
            "conversation_id": conversation_id,
            "stage": stage,
            "timestamp": datetime.utcnow().isoformat(),
            "payload": payload,
        }
        self.data.setdefault("plan_trace", []).append(entry)
        self._flush()

    def record_domain_plans(self, conversation_id: str, matches, items) -> None:
        entry = {
            'conversation_id': conversation_id,
            'stage': 'domain_plan',
            'timestamp': datetime.utcnow().isoformat(),
            'matches': [ {'name': n, 'score': sc, 'reason': rs} for (n, sc, rs) in (matches or []) ],
            'items': [ {'tool': it.get('tool'), 'type': (it.get('metadata') or {}).get('type')} for it in (items or []) ],
        }
        self.data.setdefault('plan_trace', []).append(entry)
        self._flush()

    def record_execution(self, results: Iterable[Dict[str, Any]]) -> None:
        for result in results:
            tool_name = result.get("tool")
            if not tool_name:
                continue
            tool_stats = self.data.setdefault("tool_usage", {}).setdefault(tool_name, {
                "success": 0,
                "failure": 0,
                "latencies": [],
            })
            if result.get("success"):
                tool_stats["success"] += 1
            else:
                tool_stats["failure"] += 1
            latency = result.get("response_time")
            if isinstance(latency, (int, float)):
                tool_stats["latencies"].append(latency)
        self._flush()

    def record_parallel_batch(self, info: Dict[str, Any]) -> None:
        entry = dict(info or {})
        entry["timestamp"] = datetime.utcnow().isoformat()
        self.data.setdefault("parallel_batches", []).append(entry)
        self._flush()

    def summarize_parallel_batches(self, conversation_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        batches = list(self.data.get("parallel_batches", []))
        if conversation_id:
            batches = [item for item in batches if item.get("conversation_id") == conversation_id]
        if not batches:
            return None
        count = len(batches)
        total_duration = sum(float(item.get("duration", 0) or 0.0) for item in batches)
        avg_duration = total_duration / count if count else 0.0
        total_size = sum(int(item.get("batch_size", 0) or 0) for item in batches)
        avg_size = total_size / count if count else 0.0
        max_size = max(int(item.get("batch_size", 0) or 0) for item in batches)
        servers = Counter(item.get("server", "unknown") for item in batches)
        tools = Counter(tool for item in batches for tool in item.get("tools", []) if tool)
        return {
            "count": count,
            "total_duration": round(total_duration, 4),
            "avg_duration": round(avg_duration, 4),
            "avg_batch_size": round(avg_size, 2),
            "max_batch_size": max_size,
            "server_distribution": dict(servers),
            "tool_distribution": dict(tools),
        }

    def record_evaluation(self, evaluation: Dict[str, Any]) -> None:
        self.data.setdefault("runs", []).append({
            "timestamp": datetime.utcnow().isoformat(),
            "evaluation": evaluation,
        })
        self._flush()

    def tool_success_rate(self, tool_name: str) -> float:
        stats = self.data.get("tool_usage", {}).get(tool_name)
        if not stats:
            return 0.0
        total = stats.get("success", 0) + stats.get("failure", 0)
        if total == 0:
            return 0.0
        return stats.get("success", 0) / total

    def average_latency(self, tool_name: str) -> float | None:
        stats = self.data.get("tool_usage", {}).get(tool_name)
        if not stats:
            return None
        latencies: List[float] = stats.get("latencies", [])
        if not latencies:
            return None
        return statistics.mean(latencies)

    def rank_tools(self, candidates: Iterable[str]) -> List[str]:
        scored = []
        for name in candidates:
            score = self.tool_success_rate(name)
            latency = self.average_latency(name)
            if latency is not None and latency > 0:
                score -= min(0.2, latency / 20)
            scored.append((score, name))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [name for _, name in scored]

    def snapshot(self) -> Dict[str, Any]:
        return {
            "tool_usage": self.data.get("tool_usage", {}),
            "runs_recorded": len(self.data.get("runs", [])),
            "plan_trace_records": len(self.data.get("plan_trace", [])),
        }
