from __future__ import annotations

import json
import time
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple


class RulesRegistry:
    """集中管理意图与特征词典，可选自动检测文件更新。"""

    DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "intent_rules.json"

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
    # Public accessors
    # ------------------------------------------------------------------
    def transit_triggers(self) -> Tuple[str, ...]:
        return self._get_list("transit_triggers")

    def poi_suffixes(self) -> Tuple[str, ...]:
        return self._get_list("poi_suffixes")

    def hotel_features(self) -> Tuple[str, ...]:
        return self._get_list("hotel_features")

    def no_accommodation_triggers(self) -> Tuple[str, ...]:
        """用于识别用户明确否定住宿需求的触发词集合（配置驱动）。"""
        return self._get_list("no_accommodation_triggers")

    def city_suffixes(self) -> Tuple[str, ...]:
        return self._get_list("city_suffixes", default=("市", "县", "区", "州", "盟", "旗"))

    def plan_defaults(self) -> Dict[str, Any]:
        self._ensure_fresh()
        entry = self._payload.get("plan_defaults")
        if isinstance(entry, dict):
            return {str(key): value for key, value in entry.items()}
        return {}

    def relative_days(self) -> Dict[str, int]:
        raw = self._get_dict("relative_days")
        parsed: Dict[str, int] = {}
        for key, value in raw.items():
            try:
                parsed[str(key)] = int(value)
            except (TypeError, ValueError):
                continue
        return parsed

    def weekday_map(self) -> Dict[str, int]:
        raw = self._get_dict("weekday_map")
        parsed: Dict[str, int] = {}
        for key, value in raw.items():
            try:
                parsed[str(key)] = int(value)
            except (TypeError, ValueError):
                continue
        return parsed

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _get_list(self, key: str, default: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
        self._ensure_fresh()
        raw = self._payload.get(key)
        if isinstance(raw, (list, tuple)):
            values: Iterable[str] = (str(item) for item in raw if isinstance(item, (str, int, float)))
            normalized = tuple(str(item) for item in values if str(item))
            if normalized:
                return normalized
        if default is None:
            return tuple()
        return tuple(str(item) for item in default if item)

    def _get_dict(self, key: str, default: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._ensure_fresh()
        raw = self._payload.get(key)
        if isinstance(raw, dict):
            return {str(k): raw[k] for k in raw}
        return dict(default or {})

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


_global_registry: Optional[RulesRegistry] = None


def get_rules_registry() -> RulesRegistry:
    global _global_registry
    if _global_registry is None:
        _global_registry = RulesRegistry()
    return _global_registry


__all__ = ["RulesRegistry", "get_rules_registry"]
