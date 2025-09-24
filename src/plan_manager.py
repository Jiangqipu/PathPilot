from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Set


class PlanManager:
    """Manage structured execution plans and provide derived hints/telemetry."""

    STATUS_PENDING = "pending"
    STATUS_SUCCEEDED = "succeeded"
    STATUS_FAILED = "failed"

    _VALID_STATUS = {STATUS_PENDING, STATUS_SUCCEEDED, STATUS_FAILED}

    _DEFAULT_STATUS_LABELS = {
        STATUS_PENDING: "待执行",
        STATUS_SUCCEEDED: "已完成",
        STATUS_FAILED: "需关注",
    }

    _DEFAULT_HINT_TEMPLATES = {
        STATUS_PENDING: "计划任务：调用 {tool}，参数 {args}",
        STATUS_FAILED: "计划任务失败：重新评估 {tool} 参数 {args}。上次错误：{error}",
        "default": "计划任务：调用 {tool}",
    }

    DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "plan_manager.json"

    def __init__(self, max_hint_items: int = 3, config_path: Path | None = None) -> None:
        self._config_path = config_path or self.DEFAULT_CONFIG_PATH
        self._config = self._load_config()
        self.max_hint_items = int(self._config.get("max_hint_items", max_hint_items))
        self.status_labels = {**self._DEFAULT_STATUS_LABELS, **self._config.get("status_labels", {})}
        self.hint_templates = {**self._DEFAULT_HINT_TEMPLATES, **self._config.get("hint_templates", {})}
        self.telemetry_limit = int(self._config.get("telemetry_max_items", 12))

    # ------------------------------------------------------------------
    # Plan lifecycle helpers
    # ------------------------------------------------------------------
    def prepare_initial_plan(self, raw_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Normalise raw plan items from upstream analysers."""
        return self._normalize(raw_items)

    def merge_plan(self, existing: List[Dict[str, Any]], additions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Merge new items into an existing plan while preserving metadata."""
        base = {self._signature(item.get("tool"), item.get("args", {})): item for item in self._normalize(existing)}
        for item in self._normalize(additions):
            signature = self._signature(item.get("tool"), item.get("args", {}))
            current = base.get(signature)
            if current:
                current["priority"] = max(float(current.get("priority", 0.0)), float(item.get("priority", 0.0)))
                current.setdefault("metadata", {}).update(item.get("metadata", {}))
                current["adjusted_priority"] = max(
                    float(current.get("adjusted_priority", current.get("priority", 0.0))),
                    float(item.get("adjusted_priority", item.get("priority", 0.0)))
                )
                if current.get("status") == self.STATUS_FAILED:
                    current["status"] = self.STATUS_PENDING
            else:
                base[signature] = item
        return self._sort_plan(list(base.values()))

    def mark_results(
        self,
        plan: List[Dict[str, Any]],
        tool_calls: List[Dict[str, Any]],
        tool_messages: List[Any],
        completed_signatures: Optional[Set[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Update plan items with execution outcomes."""
        normalized = self._normalize(plan)
        completed = set(completed_signatures or [])
        call_lookup: Dict[str, Dict[str, Any]] = {}
        for call in tool_calls or []:
            call_id = call.get("id")
            if call_id:
                call_lookup[str(call_id)] = call
        results_by_signature: Dict[str, Dict[str, Any]] = {}
        for message in tool_messages or []:
            call = call_lookup.get(getattr(message, "tool_call_id", "") or "")
            if not call:
                continue
            signature = self._signature(call.get("name"), call.get("args", {}))
            payload = self._safe_json(getattr(message, "content", None))
            if payload:
                results_by_signature[signature] = payload
        for item in normalized:
            signature = self._signature(item.get("tool"), item.get("args", {}))
            payload = results_by_signature.get(signature)
            if payload is None:
                if signature in completed:
                    item["status"] = self.STATUS_SUCCEEDED
                    item.pop("last_error", None)
                    item.pop("last_error_type", None)
                    item.setdefault("last_result_excerpt", "")
                continue
            item["attempts"] = int(item.get("attempts", 0)) + 1
            if payload.get("success") is True:
                item["status"] = self.STATUS_SUCCEEDED
                item.pop("last_error", None)
                item.pop("last_error_type", None)
                item["last_result_excerpt"] = self._summarize(payload.get("result"))
            elif payload.get("success") is False:
                item["status"] = self.STATUS_FAILED
                item["last_error"] = payload.get("error") or payload.get("error_details") or payload.get("message")
                item["last_error_type"] = payload.get("error_type")
            else:
                item["last_result_excerpt"] = self._summarize(payload)
        return normalized

    def collect_hints(self, plan: List[Dict[str, Any]]) -> List[str]:
        """Generate compact hints for LLM routing based on plan status."""
        normalized = self._normalize(plan)
        ranked: List[tuple[float, str]] = []
        for item in normalized:
            status = item.get("status", self.STATUS_PENDING)
            metadata = item.get("metadata", {})
            if metadata.get("suppress_hint"):
                continue
            if status == self.STATUS_SUCCEEDED:
                continue
            priority = float(item.get("adjusted_priority", item.get("priority", 0.0)) or 0.0)
            tool_name = (item.get("tool") or "").replace("__", ".")
            args_summary = self._format_args(item.get("args", {}))
            if status == self.STATUS_FAILED:
                error = item.get("last_error") or "原因未知"
            else:
                error = item.get("last_result_excerpt") or ""
            template = self.hint_templates.get(status) or self.hint_templates.get("default")
            hint = template.format(tool=tool_name, args=args_summary, error=error)
            ranked.append((priority, hint))
        ranked.sort(key=lambda x: (-x[0], x[1]))
        return [hint for _, hint in ranked[: self.max_hint_items]]

    def status_label(self, status: str) -> str:
        return self.status_labels.get(status, status or self.STATUS_PENDING)

    def telemetry_payload(self, plan: List[Dict[str, Any]]) -> Dict[str, Any]:
        normalized = self._normalize(plan)
        status_counts = Counter(item.get("status", self.STATUS_PENDING) for item in normalized)
        items: List[Dict[str, Any]] = []
        for item in normalized[: self.telemetry_limit]:
            items.append({
                "tool": item.get("tool"),
                "status": item.get("status", self.STATUS_PENDING),
                "priority": item.get("priority"),
                "adjusted_priority": item.get("adjusted_priority"),
                "attempts": item.get("attempts", 0),
                "metadata": item.get("metadata", {}),
            })
        return {
            "items": items,
            "status_counts": dict(status_counts),
            "total": len(normalized),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _load_config(self) -> Dict[str, Any]:
        if self._config_path.exists():
            try:
                with self._config_path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if isinstance(payload, dict):
                    return payload
            except json.JSONDecodeError:
                return {}
        return {}

    def _normalize(self, items: List[Dict[str, Any]] | None) -> List[Dict[str, Any]]:
        normalized: List[Dict[str, Any]] = []
        seen = set()
        if not items:
            return normalized
        for item in items:
            if not isinstance(item, dict):
                continue
            tool = item.get("tool")
            if not tool:
                continue
            args = item.get("args", {})
            if not isinstance(args, dict):
                args = {}
            signature = self._signature(tool, args)
            if signature in seen:
                continue
            entry = deepcopy(item)
            entry["tool"] = tool
            entry["args"] = deepcopy(args)
            entry.setdefault("metadata", {})
            entry.setdefault("priority", float(entry.get("priority", 0.0)))
            entry.setdefault("adjusted_priority", float(entry.get("adjusted_priority", entry.get("priority", 0.0))))
            status = entry.get("status", self.STATUS_PENDING)
            entry["status"] = status if status in self._VALID_STATUS else self.STATUS_PENDING
            entry["attempts"] = int(entry.get("attempts", 0))
            normalized.append(entry)
            seen.add(signature)
        return self._sort_plan(normalized)

    def _sort_plan(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return sorted(
            items,
            key=lambda x: (
                -float(x.get("adjusted_priority", x.get("priority", 0.0)) or 0.0),
                x.get("tool", ""),
            ),
        )

    def _signature(self, tool: str | None, args: Dict[str, Any]) -> str:
        if not tool:
            return ""
        try:
            args_payload = json.dumps(args, sort_keys=True, ensure_ascii=False)
        except TypeError:
            args_payload = str(args)
        return f"{tool}|{args_payload}"

    def _safe_json(self, content: Any) -> Dict[str, Any]:
        if isinstance(content, dict):
            return content
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
                return parsed if isinstance(parsed, dict) else {}
            except (json.JSONDecodeError, TypeError):
                return {}
        return {}

    def _summarize(self, result: Any) -> str:
        if result is None:
            return ''
        if isinstance(result, (str, int, float)):
            text = str(result)
        else:
            try:
                text = json.dumps(result, ensure_ascii=False)
            except (TypeError, ValueError):
                text = str(result)
        text = text.strip()
        return text if len(text) <= 120 else f"{text[:117]}..."

    def _format_args(self, args: Dict[str, Any]) -> str:
        if not args:
            return '{}'
        try:
            text = json.dumps(args, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            text = str(args)
        return text if len(text) <= 80 else f"{text[:77]}..."
