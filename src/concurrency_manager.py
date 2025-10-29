from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Dict, Optional

from src.telemetry import TelemetryRecorder


class ConcurrencyManager:
    """Centralises execution limits and timeout guards for async tasks."""

    def __init__(self, telemetry: Optional[TelemetryRecorder] = None) -> None:
        self._telemetry = telemetry
        self._limits: Dict[str, Optional[int]] = {
            "default": None,
            "tool": None,
            "subgraph": None,
        }
        self._timeouts: Dict[str, Optional[float]] = {
            "default": None,
            "tool": None,
            "subgraph": None,
        }
        self._semaphores: Dict[str, Optional[asyncio.Semaphore]] = {
            key: None for key in self._limits
        }

    # ------------------------------------------------------------------
    # Configuration helpers
    # ------------------------------------------------------------------
    def export_config(self) -> Dict[str, Optional[float | int]]:
        return {
            "default_limit": self._limits["default"],
            "tool_limit": self._limits["tool"],
            "subgraph_limit": self._limits["subgraph"],
            "default_timeout": self._timeouts["default"],
            "tool_timeout": self._timeouts["tool"],
            "subgraph_timeout": self._timeouts["subgraph"],
        }

    def configure_from_dict(self, config: Dict[str, Any]) -> None:
        if not isinstance(config, dict):
            return
        self._set_limit("default", config.get("default_limit"))
        self._set_limit("tool", config.get("tool_limit"))
        self._set_limit("subgraph", config.get("subgraph_limit"))
        self._set_timeout("default", config.get("default_timeout"))
        self._set_timeout("tool", config.get("tool_timeout"))
        self._set_timeout("subgraph", config.get("subgraph_timeout"))

    def set_limit(self, kind: str, limit: Optional[int]) -> None:
        key = kind if kind in self._limits else "default"
        self._set_limit(key, limit)

    def set_timeout(self, kind: str, timeout: Optional[float]) -> None:
        key = kind if kind in self._timeouts else "default"
        self._set_timeout(key, timeout)

    def limit_for(self, kind: str) -> Optional[int]:
        return self._limits.get(kind, self._limits["default"])

    def timeout_for(self, kind: str) -> Optional[float]:
        timeout = self._timeouts.get(kind)
        if timeout is not None:
            return timeout
        return self._timeouts.get("default")

    # ------------------------------------------------------------------
    # Execution helpers
    # ------------------------------------------------------------------
    async def run(
        self,
        kind: str,
        coro: Awaitable[Any],
        *,
        timeout: Optional[float] = None,
        label: Optional[str] = None,
    ) -> Any:
        semaphore = self._semaphores.get(kind) or self._semaphores.get("default")
        effective_timeout = timeout if timeout is not None else self.timeout_for(kind)
        if semaphore is None:
            return await self._await_with_timeout(coro, effective_timeout, kind, label)
        async with semaphore:
            return await self._await_with_timeout(coro, effective_timeout, kind, label)

    @asynccontextmanager
    async def slot(self, kind: str) -> Any:
        semaphore = self._semaphores.get(kind) or self._semaphores.get("default")
        if semaphore is None:
            yield
            return
        async with semaphore:
            yield

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _set_limit(self, key: str, value: Optional[Any]) -> None:
        limit = self._normalize_limit(value)
        self._limits[key] = limit
        self._semaphores[key] = None if limit is None else asyncio.Semaphore(limit)

    def _set_timeout(self, key: str, value: Optional[Any]) -> None:
        self._timeouts[key] = self._normalize_timeout(value)

    async def _await_with_timeout(
        self,
        awaitable: Awaitable[Any],
        timeout: Optional[float],
        kind: str,
        label: Optional[str],
    ) -> Any:
        if timeout is None or timeout <= 0:
            return await awaitable
        try:
            return await asyncio.wait_for(awaitable, timeout=timeout)
        except asyncio.TimeoutError:
            self._record_timeout(kind, label, timeout)
            raise

    def _record_timeout(self, kind: str, label: Optional[str], timeout: float) -> None:
        if not self._telemetry:
            return
        try:
            self._telemetry.record_timeout(kind=kind, label=label, timeout=timeout)
        except Exception:
            pass

    @staticmethod
    def _normalize_limit(value: Optional[Any]) -> Optional[int]:
        if value is None:
            return None
        try:
            limit = int(value)
        except (TypeError, ValueError):
            return None
        return limit if limit > 0 else None

    @staticmethod
    def _normalize_timeout(value: Optional[Any]) -> Optional[float]:
        if value is None:
            return None
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            return None
        return seconds if seconds > 0 else None


__all__ = ["ConcurrencyManager"]
