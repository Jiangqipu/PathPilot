from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional


class CommandRegistry:
    """Load command metadata and provide helper lookups."""

    _CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "tool_commands.json"

    def __init__(self) -> None:
        self._commands: Dict[str, Dict[str, Any]] = {}
        self._load()

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        self._load()

    def _load(self) -> None:
        if not self._CONFIG_PATH.exists():
            self._commands = {}
            return
        try:
            payload = json.loads(self._CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            self._commands = {}
            return
        commands = payload.get("commands") if isinstance(payload, dict) else None
        if isinstance(commands, dict):
            self._commands = {str(k): dict(v) for k, v in commands.items() if isinstance(v, dict)}
        else:
            self._commands = {}

    # ------------------------------------------------------------------
    def get(self, tool_name: str) -> Dict[str, Any]:
        return dict(self._commands.get(tool_name) or {})

    def label(self, tool_name: str) -> Optional[str]:
        data = self._commands.get(tool_name)
        if isinstance(data, dict):
            label = data.get("label")
            if isinstance(label, str) and label.strip():
                return label.strip()
        return None

    def description(self, tool_name: str) -> Optional[str]:
        data = self._commands.get(tool_name)
        if isinstance(data, dict):
            desc = data.get("description")
            if isinstance(desc, str) and desc.strip():
                return desc.strip()
        return None

    def parameters_override(self, tool_name: str) -> Optional[Dict[str, Any]]:
        data = self._commands.get(tool_name)
        if isinstance(data, dict):
            params = data.get("parameters")
            if isinstance(params, dict):
                return params
        return None


__all__ = ["CommandRegistry"]
