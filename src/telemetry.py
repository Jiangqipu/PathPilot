from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
import os
import httpx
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
            "plan_critic": [],
        }
        self.sdk_config = self._load_sdk_config()
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if isinstance(payload, dict):
                    self.data.update(payload)
                    self.data.setdefault("tool_usage", {})
                    self.data.setdefault("runs", [])
                    self.data.setdefault("plan_trace", [])
                    self.data.setdefault("plan_critic", [])
            except json.JSONDecodeError:
                pass

    def _load_sdk_config(self) -> Dict[str, Any]:
        cfg_path = Path("config/langgraph_sdk.json")
        if not cfg_path.exists():
            return {}
        try:
            with cfg_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle) or {}
            return payload if isinstance(payload, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def sdk_enabled(self) -> bool:
        return bool(self.sdk_config.get("enabled"))

    def _sdk_api_key(self) -> Optional[str]:
        env_key = self.sdk_config.get("api_key_env")
        if isinstance(env_key, str) and env_key:
            return os.getenv(env_key)
        return None

    def _sdk_endpoint(self) -> Optional[str]:
        endpoint = self.sdk_config.get("endpoint")
        if isinstance(endpoint, str) and endpoint:
            return endpoint
        return None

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
        self._maybe_send_sdk({"type": "plan_created", "conversation_id": conversation_id, "payload": run_entry})

    def record_plan_state(self, conversation_id: str, stage: str, payload: Dict[str, Any]) -> None:
        entry = {
            "conversation_id": conversation_id,
            "stage": stage,
            "timestamp": datetime.utcnow().isoformat(),
            "payload": payload,
        }
        self.data.setdefault("plan_trace", []).append(entry)
        self._flush()
        self._maybe_send_sdk({"type": "plan_state", "conversation_id": conversation_id, "payload": entry})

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

    def record_plan_critic(self, conversation_id: str, detail: Dict[str, Any]) -> None:
        entry = {
            "conversation_id": conversation_id,
            "timestamp": datetime.utcnow().isoformat(),
            "detail": detail,
        }
        self.data.setdefault("plan_critic", []).append(entry)
        self._flush()
        self._maybe_send_sdk({"type": "plan_critic", "conversation_id": conversation_id, "payload": entry})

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
        self._maybe_send_sdk({"type": "execution_batch", "payload": list(results)})

    def record_evaluation(self, evaluation: Dict[str, Any]) -> None:
        self.data.setdefault("runs", []).append({
            "timestamp": datetime.utcnow().isoformat(),
            "evaluation": evaluation,
        })
        self._flush()
        self._maybe_send_sdk({"type": "evaluation", "payload": evaluation})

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
            "plan_critic_records": len(self.data.get("plan_critic", [])),
        }

    def _maybe_send_sdk(self, event: Dict[str, Any]) -> None:
        if not self.sdk_enabled:
            return
        endpoint = self._sdk_endpoint()
        api_key = self._sdk_api_key()
        if not endpoint or not api_key:
            return
        try:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            timeout = float(self.sdk_config.get("timeout", 5.0))
            with httpx.Client(timeout=timeout) as client:
                client.post(endpoint, json=event, headers=headers)
        except Exception:
            pass
