from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

LOGGER = logging.getLogger(__name__)

try:  # optional async sqlite support
    import aiosqlite  # type: ignore
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver  # type: ignore
except Exception:  # pragma: no cover - fall back when optional deps missing
    aiosqlite = None  # type: ignore
    AsyncSqliteSaver = None  # type: ignore


class CheckpointManager:
    """Manage LangGraph checkpointer lifecycle based on configuration."""

    DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "checkpoint.json"

    def __init__(self, config_path: Optional[Path | str] = None) -> None:
        self._config_path = Path(config_path or self.DEFAULT_CONFIG_PATH)
        self._config = self._load_config()
        self.enabled = bool(self._config.get("enabled", True))
        self.backend = str(self._config.get("backend", "sqlite")).lower()
        self.namespace = str(self._config.get("namespace", "pathpilot"))
        self._saver: Optional[BaseCheckpointSaver[str]] = None
        self._conn = None
        self._ready = False

    @property
    def saver(self) -> Optional[BaseCheckpointSaver[str]]:
        return self._saver

    async def setup(self) -> Optional[BaseCheckpointSaver[str]]:
        if not self.enabled:
            return None
        if self._ready:
            return self._saver
        if self.backend == "sqlite":
            if AsyncSqliteSaver is None or aiosqlite is None:
                LOGGER.warning("AsyncSqliteSaver unavailable, falling back to in-memory checkpoints")
                self._saver = InMemorySaver()
                self._ready = True
                return self._saver
            sqlite_cfg = self._config.get("sqlite", {}) if isinstance(self._config.get("sqlite"), dict) else {}
            db_path = Path(sqlite_cfg.get("path", "storage/checkpoints/pathpilot.sqlite3"))
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = await aiosqlite.connect(str(db_path))
            pragmas = sqlite_cfg.get("pragmas") if isinstance(sqlite_cfg.get("pragmas"), dict) else {}
            for key, value in pragmas.items():
                try:
                    await self._conn.execute(f"PRAGMA {key}={value}")
                except Exception as exc:  # pragma: no cover - invalid pragma
                    LOGGER.warning("Failed to apply sqlite PRAGMA %s=%s: %s", key, value, exc)
            await self._conn.commit()
            self._saver = AsyncSqliteSaver(self._conn)
            LOGGER.info("Async checkpoint database initialised at %s", db_path)
        elif self.backend in {"memory", "inmemory"}:
            self._saver = InMemorySaver()
        else:
            LOGGER.warning("Unknown checkpoint backend '%s'; disabling checkpointing", self.backend)
            self.enabled = False
            self._saver = None
        self._ready = True
        return self._saver

    def make_config(self, thread_id: str, *, namespace: Optional[str] = None) -> Dict[str, Any]:
        if not self.enabled:
            return {}
        payload = {"thread_id": thread_id}
        ns = namespace or self.namespace
        if ns:
            payload["checkpoint_ns"] = ns
        return payload

    async def areset_thread(self, thread_id: str) -> None:
        if not self.enabled or not self._saver:
            return
        try:
            if hasattr(self._saver, "adelete_thread"):
                await self._saver.adelete_thread(thread_id)  # type: ignore[attr-defined]
            else:
                self._saver.delete_thread(thread_id)
        except Exception as exc:  # pragma: no cover - defensive logging
            LOGGER.warning("Failed to delete checkpoint thread %s: %s", thread_id, exc)

    async def aclose(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _load_config(self) -> Dict[str, Any]:
        if not self._config_path.exists():
            return {
                "enabled": True,
                "backend": "sqlite",
                "namespace": "pathpilot",
                "sqlite": {"path": "storage/checkpoints/pathpilot.sqlite3"},
            }
        try:
            with self._config_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle) or {}
            if isinstance(payload, dict):
                return payload
        except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover
            LOGGER.warning("Unable to load checkpoint config: %s", exc)
        return {}


__all__ = ["CheckpointManager"]
