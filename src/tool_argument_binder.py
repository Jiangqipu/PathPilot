from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional


class ToolArgumentBinder:
    """Data-driven tool argument filler based on config/tool_binding_rules.json."""

    DEFAULT_CONFIG_PATH = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "config", "tool_binding_rules.json")
    )

    def __init__(self, config_path: Optional[str] = None) -> None:
        self._config_path = config_path or self.DEFAULT_CONFIG_PATH
        self._rules = self._load_rules()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def bind(
        self,
        tool_name: Optional[str],
        tool_args: Dict[str, Any],
        *,
        plan_item: Optional[Dict[str, Any]] = None,
        analysis: Optional[Dict[str, Any]] = None,
        state: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Fill missing arguments following the configured precedence."""
        if not tool_name:
            return False
        rules = self._rules.get(tool_name)
        if not rules:
            return False

        changed = False
        contexts = {
            "plan": plan_item or {},
            "analysis": analysis or {},
            "state": state or {},
            "tool": tool_args,
        }
        for param, candidates in rules.items():
            if not self._needs_binding(tool_args, param):
                continue
            for expr in candidates:
                value = self._resolve_expression(expr, contexts)
                if value is None:
                    continue
                if isinstance(value, str) and not value.strip():
                    continue
                tool_args[param] = value
                changed = True
                break
        return changed

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _load_rules(self) -> Dict[str, Dict[str, List[str]]]:
        if not os.path.exists(self._config_path):
            return {}
        try:
            with open(self._config_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (json.JSONDecodeError, OSError):
            return {}
        rules = payload.get("rules") if isinstance(payload, dict) else None
        if not isinstance(rules, dict):
            return {}
        normalized: Dict[str, Dict[str, List[str]]] = {}
        for tool, params in rules.items():
            if not isinstance(params, dict):
                continue
            param_rules: Dict[str, List[str]] = {}
            for param, expr_list in params.items():
                if isinstance(expr_list, list):
                    filtered = [str(item) for item in expr_list if isinstance(item, (str, int, float))]
                    if filtered:
                        param_rules[str(param)] = filtered
            if param_rules:
                normalized[str(tool)] = param_rules
        return normalized

    def _needs_binding(self, tool_args: Dict[str, Any], param: str) -> bool:
        if param not in tool_args:
            return True
        value = tool_args.get(param)
        if value is None:
            return True
        if isinstance(value, str) and not value.strip():
            return True
        return False

    def _resolve_expression(self, expression: str, contexts: Dict[str, Any]) -> Any:
        parts = self._split_expression(expression)
        if not parts:
            return None
        head = parts[0]
        current = self._resolve_root(head, contexts)
        for segment in parts[1:]:
            if current is None:
                return None
            segment_value = segment
            if segment.startswith("{") and segment.endswith("}"):
                inner = segment[1:-1]
                segment_value = self._resolve_expression(inner, contexts)
                if segment_value is None:
                    return None
            current = self._descend(current, segment_value)
        return current

    def _split_expression(self, expression: str) -> List[str]:
        parts: List[str] = []
        buffer: List[str] = []
        depth = 0
        for ch in str(expression):
            if ch == '.' and depth == 0:
                if buffer:
                    parts.append(''.join(buffer))
                    buffer = []
                continue
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth = max(depth - 1, 0)
            buffer.append(ch)
        if buffer:
            parts.append(''.join(buffer))
        return parts

    def _resolve_root(self, name: str, contexts: Dict[str, Any]) -> Any:
        if name == "plan":
            return contexts.get("plan")
        if name == "analysis":
            return contexts.get("analysis")
        if name == "state":
            return contexts.get("state")
        if name == "tool":
            return contexts.get("tool")
        # literal fallback
        return name

    def _descend(self, current: Any, key: Any) -> Any:
        if current is None:
            return None
        if isinstance(current, dict):
            return current.get(key)
        if isinstance(current, (list, tuple)):
            try:
                index = int(key)
                if 0 <= index < len(current):
                    return current[index]
            except (TypeError, ValueError):
                return None
        return None
