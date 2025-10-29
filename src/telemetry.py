from __future__ import annotations

import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence
import os
import httpx
from datetime import UTC, datetime


class TelemetryRecorder:
    """记录工具调用与评估结果，并允许根据历史数据排序工具。"""

    DEFAULT_PATH = Path("logs/telemetry.json")

    def __init__(
        self,
        path: Path | None = None,
        sdk_client_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.path = path or self.DEFAULT_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data: Dict[str, Any] = {
            "tool_usage": {},
            "runs": [],
            "plan_trace": [],
            "parallel_batches": [],
            "plan_critic": [],
            "model_decisions": [],
            "tool_history": {},
            "city_normalization": [],
            "timeouts": [],
        }
        self._history_limit = 50
        self.sdk_config = self._load_sdk_config()
        self._sdk_client_factory = sdk_client_factory
        self._sdk_client: Any = None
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
                    self.data.setdefault("parallel_batches", [])
                    self.data.setdefault("plan_critic", [])
                    self.data.setdefault("model_decisions", [])
                    self.data.setdefault("tool_history", {})
                    self.data.setdefault("city_normalization", [])
                    self.data.setdefault("timeouts", [])
            except json.JSONDecodeError:
                pass

    def _load_sdk_config(self) -> Dict[str, Any]:
        cfg_path = Path("config/langgraph_sdk.json")
        if not cfg_path.exists():
            return {}
        try:
            with cfg_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle) or {}
            if not isinstance(payload, dict):
                return {}
            payload.setdefault("mode", "http")
            payload.setdefault("namespace", ["pathpilot", "telemetry"])
            payload.setdefault("index_fields", ["event.type", "event.conversation_id"])
            return payload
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

    def _sdk_url(self) -> Optional[str]:
        url = self.sdk_config.get("url")
        if isinstance(url, str) and url:
            return url
        endpoint = self._sdk_endpoint()
        if endpoint:
            return endpoint.rsplit("/telemetry", 1)[0]
        return None

    def _flush(self) -> None:
        with self.path.open("w", encoding="utf-8") as handle:
            json.dump(self.data, handle, ensure_ascii=False, indent=2)

    def record_plan(self, conversation_id: str, plan: Iterable[Dict[str, Any]]) -> None:
        plan_list = list(plan)
        run_entry = {
            "conversation_id": conversation_id,
            "timestamp": datetime.now(UTC).isoformat(),
            "planned_tools": [item.get("tool") for item in plan_list],
        }
        self.data.setdefault("runs", []).append(run_entry)
        self._flush()
        self._maybe_send_sdk({"type": "plan_created", "conversation_id": conversation_id, "payload": run_entry})

    def record_plan_state(self, conversation_id: str, stage: str, payload: Dict[str, Any]) -> None:
        entry = {
            "conversation_id": conversation_id,
            "stage": stage,
            "timestamp": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
        self.data.setdefault("plan_trace", []).append(entry)
        self._flush()
        self._maybe_send_sdk({"type": "plan_state", "conversation_id": conversation_id, "payload": entry})

    def record_domain_plans(self, conversation_id: str, matches, items) -> None:
        entry = {
            'conversation_id': conversation_id,
            'stage': 'domain_plan',
            'timestamp': datetime.now(UTC).isoformat(),
            'matches': [ {'name': n, 'score': sc, 'reason': rs} for (n, sc, rs) in (matches or []) ],
            'items': [ {'tool': it.get('tool'), 'type': (it.get('metadata') or {}).get('type')} for it in (items or []) ],
        }
        self.data.setdefault('plan_trace', []).append(entry)
        self._flush()

    def record_plan_critic(self, conversation_id: str, detail: Dict[str, Any]) -> None:
        entry = {
            "conversation_id": conversation_id,
            "timestamp": datetime.now(UTC).isoformat(),
            "detail": detail,
        }
        self.data.setdefault("plan_critic", []).append(entry)
        self._flush()
        self._maybe_send_sdk({"type": "plan_critic", "conversation_id": conversation_id, "payload": entry})

    def record_model_decision(self, conversation_id: str, detail: Dict[str, Any]) -> None:
        entry = {
            "conversation_id": conversation_id,
            "timestamp": datetime.now(UTC).isoformat(),
            "detail": detail,
        }
        self.data.setdefault("model_decisions", []).append(entry)
        self._flush()
        self._maybe_send_sdk({"type": "model_decision", "conversation_id": conversation_id, "payload": entry})

    def record_execution(self, results: Iterable[Dict[str, Any]]) -> None:
        payload = []
        for result in results:
            payload.append(result)
            tool_name = result.get("tool")
            if not tool_name:
                continue
            tool_stats = self.data.setdefault("tool_usage", {}).setdefault(tool_name, {
                "success": 0,
                "failure": 0,
                "latencies": [],
                "errors": {},
            })
            success = bool(result.get("success"))
            if success:
                tool_stats["success"] += 1
            else:
                tool_stats["failure"] += 1
                error_type = result.get("error_type") or "UNKNOWN"
                errors = tool_stats.setdefault("errors", {})
                errors[error_type] = errors.get(error_type, 0) + 1
            latency = result.get("response_time")
            if isinstance(latency, (int, float)):
                tool_stats["latencies"].append(latency)
            history = self.data.setdefault("tool_history", {}).setdefault(tool_name, [])
            history.append({
                "timestamp": result.get("timestamp"),
                "success": success,
                "error_type": result.get("error_type"),
                "response_time": latency,
            })
            if len(history) > self._history_limit:
                del history[:-self._history_limit]
        self._flush()
        self._maybe_send_sdk({"type": "execution_batch", "payload": payload})

    def record_city_alias(
        self,
        *,
        alias: str,
        canonical: str,
        scope: str = "global",
        root_alias: Optional[str] = None,
    ) -> None:
        entry = {
            "alias": alias,
            "canonical": canonical,
            "scope": scope,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        if root_alias:
            entry["root_alias"] = root_alias
        history = self.data.setdefault("city_normalization", [])
        history.append(entry)
        if len(history) > self._history_limit:
            del history[:-self._history_limit]
        self._flush()
        self._maybe_send_sdk({"type": "city_normalization", "payload": entry})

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
            "timestamp": datetime.now(UTC).isoformat(),
            "evaluation": evaluation,
        })
        self._flush()
        self._maybe_send_sdk({"type": "evaluation", "payload": evaluation})

    def record_timeout(self, *, kind: str, label: Optional[str], timeout: float) -> None:
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "kind": kind,
            "label": label,
            "timeout_seconds": timeout,
        }
        self.data.setdefault("timeouts", []).append(entry)
        self._flush()
        self._maybe_send_sdk({"type": "timeout", "payload": entry})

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

    def failure_stats(self, tool_name: str, window: int = 10) -> Dict[str, Any]:
        history = self.data.get("tool_history", {}).get(tool_name, [])
        if window > 0:
            history = history[-window:]
        total = len(history)
        failures = sum(1 for entry in history if not entry.get("success"))
        ratio = failures / total if total else 0.0
        error_breakdown: Dict[str, int] = {}
        for entry in history:
            if entry.get("success"):
                continue
            error = entry.get("error_type") or "UNKNOWN"
            error_breakdown[error] = error_breakdown.get(error, 0) + 1
        return {
            "total": total,
            "failures": failures,
            "failure_ratio": ratio,
            "error_breakdown": error_breakdown,
        }

    def should_circuit_break(
        self,
        tool_name: str,
        *,
        threshold: float,
        window: int,
        minimum_failures: int,
    ) -> Dict[str, Any]:
        stats = self.failure_stats(tool_name, window)
        stats["should_trip"] = (
            stats["failures"] >= minimum_failures
            and stats["failure_ratio"] >= threshold
        )
        return stats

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
            "model_decision_records": len(self.data.get("model_decisions", [])),
            "city_normalization_records": len(self.data.get("city_normalization", [])),
        }

    def _maybe_send_sdk(self, event: Dict[str, Any]) -> None:
        if not self.sdk_enabled:
            return
        mode = str(self.sdk_config.get("mode") or "http").lower()
        if mode == "store":
            self._send_via_store(event)
        else:
            self._send_via_http(event)

    def _send_via_http(self, event: Dict[str, Any]) -> None:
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

    def _get_sdk_client(self):
        if self._sdk_client is not None:
            return self._sdk_client
        factory = self._sdk_client_factory
        if factory is not None:
            try:
                self._sdk_client = factory()
                return self._sdk_client
            except Exception:
                return None
        try:
            from langgraph_sdk import get_sync_client
        except Exception:
            return None

        url = self._sdk_url()
        api_key = self._sdk_api_key()
        timeout = self.sdk_config.get("timeout")
        timeout_val = None
        if isinstance(timeout, (int, float)):
            timeout_val = timeout
        try:
            client = get_sync_client(url=url, api_key=api_key, timeout=timeout_val)
            self._sdk_client = client
            return client
        except Exception:
            return None

    def _send_via_store(self, event: Dict[str, Any]) -> None:
        client = self._get_sdk_client()
        if client is None:
            return
        namespace_raw = self.sdk_config.get("namespace") or ["pathpilot", "telemetry"]
        if isinstance(namespace_raw, str):
            namespace: Sequence[str] = [namespace_raw]
        elif isinstance(namespace_raw, Sequence):
            namespace = [str(label) for label in namespace_raw]
        else:
            namespace = ["pathpilot", "telemetry"]

        timestamp = datetime.now(UTC).isoformat()
        conversation_id = event.get("conversation_id") or "generic"
        key = f"{event.get('type', 'event')}:{conversation_id}:{timestamp}"
        record = {
            "event": event,
            "recorded_at": timestamp,
        }
        environment = self.sdk_config.get("environment")
        if isinstance(environment, str) and environment:
            record["environment"] = environment
        try:
            index_fields = self.sdk_config.get("index_fields")
            if isinstance(index_fields, list):
                index = [str(f) for f in index_fields]
            else:
                index = None
            client.store.put_item(namespace, key=key, value=record, index=index)
        except Exception:
            pass
