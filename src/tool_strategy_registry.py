from __future__ import annotations

import json
import time
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Iterable, Optional


class ToolStrategyRegistry:
    """Load strategy configuration for plan types, tool overrides and biases."""

    DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "tool_strategy.json"

    def __init__(
        self,
        config_path: Optional[Path | str] = None,
        *,
        auto_reload: bool = True,
        refresh_interval: float = 5.0,
    ) -> None:
        self._path = Path(config_path or self.DEFAULT_PATH)
        self._auto_reload = auto_reload
        self._refresh_interval = max(refresh_interval, 0.0)
        self._lock = RLock()
        self._payload: Dict[str, Any] = {}
        self._mtime: float = 0.0
        self._last_check: float = 0.0
        self._load()

    # ------------------------------------------------------------------
    def plan_type_labels(self) -> Dict[str, str]:
        self._ensure_fresh()
        section = self._payload.get("plan_types", {})
        labels = section.get("labels") if isinstance(section, dict) else None
        if isinstance(labels, dict):
            return {str(k): str(v) for k, v in labels.items() if k and v}
        return {}

    def plan_type_overrides(self) -> Dict[str, str]:
        self._ensure_fresh()
        tools_section = self._payload.get("tools", {})
        mapping = tools_section.get("plan_type_overrides") if isinstance(tools_section, dict) else None
        if isinstance(mapping, dict):
            return {str(k): str(v) for k, v in mapping.items() if k and v}
        return {}

    def tool_entry(self, tool_name: str) -> Dict[str, Any]:
        self._ensure_fresh()
        tools_section = self._payload.get("tools", {})
        if not isinstance(tools_section, dict):
            return {}
        tool_config = tools_section.get("entries")
        if isinstance(tool_config, dict):
            payload = tool_config.get(tool_name)
            if isinstance(payload, dict):
                return dict(payload)
        return {}

    def iter_plan_types(self) -> Iterable[str]:
        return self.plan_type_labels().keys()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _ensure_fresh(self) -> None:
        if not self._auto_reload:
            return
        now = time.time()
        if now - self._last_check < self._refresh_interval:
            return
        self._last_check = now
        try:
            mtime = self._path.stat().st_mtime
        except OSError:
            return
        if mtime <= self._mtime:
            return
        self._load()

    def _load(self) -> None:
        with self._lock:
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = {}
            self._payload = payload if isinstance(payload, dict) else {}
            try:
                self._mtime = self._path.stat().st_mtime
            except OSError:
                self._mtime = time.time()
            self._last_check = time.time()


_global_registry: Optional[ToolStrategyRegistry] = None


def get_tool_strategy_registry() -> ToolStrategyRegistry:
    global _global_registry
    if _global_registry is None:
        _global_registry = ToolStrategyRegistry()
    return _global_registry


__all__ = ["ToolStrategyRegistry", "get_tool_strategy_registry"]
