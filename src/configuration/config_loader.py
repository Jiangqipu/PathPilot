from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Optional
import copy


@dataclass
class _ConfigEntry:
    name: str
    path: Path
    auto_reload: bool = True
    refresh_interval: float = 2.0
    default: Dict[str, Any] = field(default_factory=dict)
    payload: Dict[str, Any] = field(default_factory=dict)
    _last_check: float = field(default_factory=lambda: 0.0)
    _mtime: Optional[float] = None


class ConfigLoader:
    """Lightweight JSON 配置加载器，支持按需热加载。"""

    def __init__(self) -> None:
        self._entries: Dict[str, _ConfigEntry] = {}
        self._lock = RLock()

    def register(
        self,
        name: str,
        path: Path | str,
        *,
        auto_reload: bool = True,
        refresh_interval: float = 2.0,
        default: Optional[Dict[str, Any]] = None,
    ) -> None:
        path_obj = Path(path).expanduser().resolve()
        entry = _ConfigEntry(
            name=name,
            path=path_obj,
            auto_reload=auto_reload,
            refresh_interval=max(0.0, float(refresh_interval)),
            default=copy.deepcopy(default) if isinstance(default, dict) else {},
        )
        with self._lock:
            self._entries[name] = entry
            self._reload_entry(entry)

    def get(self, name: str) -> Dict[str, Any]:
        entry = self._entries.get(name)
        if entry is None:
            raise KeyError(f"config '{name}' not registered")
        self._ensure_fresh(entry)
        return copy.deepcopy(entry.payload)

    def refresh(self, name: str) -> Dict[str, Any]:
        entry = self._entries.get(name)
        if entry is None:
            raise KeyError(f"config '{name}' not registered")
        with self._lock:
            self._reload_entry(entry)
            return copy.deepcopy(entry.payload)

    # ------------------------------------------------------------------
    def _ensure_fresh(self, entry: _ConfigEntry) -> None:
        if not entry.auto_reload:
            return
        now = time.time()
        if now - entry._last_check < entry.refresh_interval:
            return
        entry._last_check = now
        try:
            mtime = entry.path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime is None or mtime != entry._mtime:
            with self._lock:
                self._reload_entry(entry)

    def _reload_entry(self, entry: _ConfigEntry) -> None:
        try:
            raw = entry.path.read_text(encoding="utf-8")
            payload = json.loads(raw) if raw else {}
            if not isinstance(payload, dict):
                payload = copy.deepcopy(entry.default)
        except (OSError, json.JSONDecodeError):
            payload = copy.deepcopy(entry.default)
        entry.payload = payload or copy.deepcopy(entry.default)
        try:
            entry._mtime = entry.path.stat().st_mtime
        except OSError:
            entry._mtime = None


_global_loader: Optional[ConfigLoader] = None


def get_config_loader() -> ConfigLoader:
    global _global_loader
    if _global_loader is None:
        _global_loader = ConfigLoader()
    return _global_loader


__all__ = ["ConfigLoader", "get_config_loader"]
