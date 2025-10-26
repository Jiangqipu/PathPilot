from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Set


@dataclass(frozen=True)
class CommandMetadata:
    label: Optional[str]
    description: Optional[str]
    parameters: Optional[Dict[str, Any]]
    examples: Optional[list]


class CommandRegistry:
    """Centralised registry for command metadata loaded from configuration."""

    _CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "tool_commands.json"

    def __init__(self) -> None:
        self._commands: Dict[str, CommandMetadata] = {}
        self.refresh()

    def refresh(self) -> None:
        payload = self._load_config()
        commands = payload.get("commands") if isinstance(payload, dict) else None
        self._commands.clear()
        if not isinstance(commands, dict):
            return

        for raw_name, info in commands.items():
            if not isinstance(raw_name, str) or not raw_name:
                continue
            if not isinstance(info, dict):
                continue

            metadata = CommandMetadata(
                label=self._safe_str(info.get("label")),
                description=self._safe_str(info.get("description")),
                parameters=info.get("parameters") if isinstance(info.get("parameters"), dict) else None,
                examples=info.get("examples") if isinstance(info.get("examples"), list) else None,
            )

            for alias in self._aliases(raw_name):
                self._commands.setdefault(alias, metadata)

    def get(self, tool_name: Optional[str]) -> CommandMetadata:
        if not tool_name:
            return CommandMetadata(None, None, None, None)
        normalized = self._normalize(tool_name)
        meta = (
            self._commands.get(tool_name)
            or self._commands.get(normalized)
            or self._commands.get(normalized.replace("__", "."))
            or self._commands.get(normalized.replace(".", "__"))
            or self._commands.get(normalized.lower())
        )
        return meta or CommandMetadata(None, None, None, None)

    def label(self, tool_name: Optional[str]) -> Optional[str]:
        return self.get(tool_name).label

    def description(self, tool_name: Optional[str]) -> Optional[str]:
        return self.get(tool_name).description

    def parameters_override(self, tool_name: Optional[str]) -> Optional[Dict[str, Any]]:
        return self.get(tool_name).parameters

    def examples(self, tool_name: Optional[str]) -> Optional[list]:
        return self.get(tool_name).examples

    # ------------------------------------------------------------------
    def _aliases(self, raw: str) -> Set[str]:
        aliases: Set[str] = set()
        aliases.add(raw)
        canonical = self._normalize(raw)
        aliases.add(canonical)
        if "__" in canonical:
            aliases.add(canonical.replace("__", "."))
        if "." in canonical:
            aliases.add(canonical.replace(".", "__"))
        aliases.update({alias.lower() for alias in list(aliases)})
        return {alias for alias in aliases if alias}

    @staticmethod
    def _normalize(name: str) -> str:
        return name.strip()

    @staticmethod
    def _safe_str(value: Any) -> Optional[str]:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return None

    def _load_config(self) -> Dict[str, Any]:
        path = self._CONFIG_PATH
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}


__all__ = ["CommandRegistry", "CommandMetadata"]
