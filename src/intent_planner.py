from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Callable


@dataclass
class IntentResult:
    category: str
    slots: Dict[str, Any]
    features: list[str]
    confidence: float
    tasks: list[Dict[str, Any]]


class LLMIntentPlanner:
    """LLM驱动的意图规划器，提供缓存和置信度控制，并在必要时回退。"""

    DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "intent_llm.json"

    def __init__(
        self,
        llm_manager,
        *,
        config_path: Optional[Path | str] = None,
        llm_call: Optional[Callable[[str, Dict[str, Any], Dict[str, Any]], asyncio.Future]] = None,
    ) -> None:
        self._llm_manager = llm_manager
        self._config_path = Path(config_path or self.DEFAULT_CONFIG_PATH)
        self._config_payload: Dict[str, Any] = {}
        self._config_mtime: float = 0.0
        self._cache: Dict[str, Tuple[float, IntentResult]] = {}
        self._llm_call = llm_call
        self._lock = asyncio.Lock()
        self._load_config()

    # ------------------------------------------------------------------
    async def analyze(
        self,
        query: str,
        session_ctx: Optional[Dict[str, Any]] = None,
        *,
        history: Optional[list[Any]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        await self._ensure_fresh()
        cfg = self._config_payload
        meta: Dict[str, Any] = {"reason": "disabled"}
        if not cfg.get("enabled", True):
            return None, meta

        key = query.strip()
        if not key:
            return None, {"reason": "empty-query"}

        ttl = float(cfg.get("cache_ttl", 300) or 0)
        cached = self._cache.get(key)
        now = time.time()
        if cached:
            cached_at, result = cached
            if ttl <= 0 or now - cached_at <= ttl:
                return self._result_to_dict(result, source="cache"), {"reason": "cache"}

        llm_payload, meta = await self._call_llm(query, session_ctx or {}, cfg, history or [])
        if not llm_payload:
            return None, meta

        confidence = float(llm_payload.get("confidence", 0.0) or 0.0)
        min_conf = float(cfg.get("min_confidence", 0.55))
        intent_result = IntentResult(
            category=str(llm_payload.get("category") or "general"),
            slots=self._filter_slots(llm_payload.get("slots"), cfg),
            features=self._normalize_features(llm_payload.get("features")),
            confidence=confidence,
            tasks=self._normalize_tasks(llm_payload.get("tasks")),
        )

        if ttl > 0 and confidence >= min_conf:
            self._cache[key] = (now, intent_result)

        if confidence < min_conf:
            meta = {"reason": "low-confidence", "candidate": self._result_to_dict(intent_result, source="llm")}
            return None, meta

        return self._result_to_dict(intent_result, source="llm"), {"reason": "llm"}

    # ------------------------------------------------------------------
    async def _call_llm(
        self,
        query: str,
        session_ctx: Dict[str, Any],
        cfg: Dict[str, Any],
        history: list[Any],
    ) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        if self._llm_call:
            try:
                payload = await self._llm_call(query, session_ctx, cfg)
                return payload, {"reason": "llm" if payload else "llm-no-result"}
            except Exception as exc:
                return None, {"reason": "llm-error", "error": str(exc)}

        model = getattr(self._llm_manager, "get_current_model", lambda: None)()
        if not model:
            auto = getattr(self._llm_manager, "auto_select_default_model", lambda *_: None)
            model = auto()
        if not model:
            return None, {"reason": "no-model"}

        if not hasattr(self._llm_manager, "structured_intent_completion"):
            return None, {"reason": "no-structured-api"}

        timeout = float(cfg.get("timeout", 6.0) or 6.0)
        prompt_cfg = cfg.get("prompt") or {}
        call = self._llm_manager.structured_intent_completion
        try:
            result = await asyncio.wait_for(
                call(query=query, session=session_ctx, prompt_config=prompt_cfg, history=history),
                timeout=timeout,
            )
            return result, {"reason": "llm" if result else "llm-empty"}
        except asyncio.TimeoutError:
            return None, {"reason": "timeout"}
        except Exception as exc:  # pragma: no cover (safety)
            return None, {"reason": "llm-error", "error": str(exc)}

    async def _ensure_fresh(self) -> None:
        async with self._lock:
            self._load_config()

    def _load_config(self) -> None:
        try:
            stat = self._config_path.stat()
        except OSError:
            return
        if stat.st_mtime <= self._config_mtime:
            return
        try:
            payload = json.loads(self._config_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                self._config_payload = payload
                self._config_mtime = stat.st_mtime
        except json.JSONDecodeError:
            pass

    # ------------------------------------------------------------------
    def _filter_slots(self, slots: Any, cfg: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(slots, dict):
            return {}
        allow = cfg.get("slot_allowlist")
        if isinstance(allow, list) and allow:
            allow_set = {str(item) for item in allow}
            return {k: v for k, v in slots.items() if k in allow_set and self._is_truthy(v)}
        return {k: v for k, v in slots.items() if self._is_truthy(v)}

    @staticmethod
    def _normalize_features(features: Any) -> list[str]:
        if not isinstance(features, list):
            return []
        result: list[str] = []
        seen = set()
        for item in features:
            if not isinstance(item, str):
                continue
            token = item.strip()
            if not token or token in seen:
                continue
            result.append(token)
            seen.add(token)
        return result

    @staticmethod
    def _normalize_tasks(tasks: Any) -> list[Dict[str, Any]]:
        if not isinstance(tasks, list):
            return []
        normalized: list[Dict[str, Any]] = []
        for item in tasks:
            if isinstance(item, dict):
                normalized.append(item)
        return normalized

    @staticmethod
    def _is_truthy(value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, str) and not value.strip():
            return False
        if isinstance(value, (list, tuple, set)) and not value:
            return False
        return True

    def clear_cache(self) -> None:
        self._cache.clear()

    @staticmethod
    def _result_to_dict(result: IntentResult, *, source: str) -> Dict[str, Any]:
        return {
            "category": result.category,
            "slots": dict(result.slots),
            "features": list(result.features),
            "confidence": result.confidence,
            "tasks": list(result.tasks),
            "analysis_source": source,
        }

