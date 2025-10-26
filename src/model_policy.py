from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional, Any

from src.unified_llm_manager import UnifiedLLMManager


class ModelPolicy:
    """Load per-category model preferences and apply them on demand."""

    DEFAULT_PATH = Path("config/model_policy.json")

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or self.DEFAULT_PATH
        self.data: Dict[str, Dict[str, str]] = self._load()
        self.default_model = self.data.get("default_model")
        self.task_models: Dict[str, str] = self.data.get("task_models", {})
        self._base_default_model = self.default_model
        self._base_task_models = dict(self.task_models)

    def _load(self) -> Dict[str, Dict[str, str]]:
        if not self.path.exists():
            return {}
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if isinstance(payload, dict):
                return payload
        except json.JSONDecodeError:
            return {}
        return {}

    def apply(self, category: Optional[str], llm_manager: UnifiedLLMManager) -> None:
        if not category:
            return
        preferred = self.task_models.get(category)
        if not preferred:
            return
        current = llm_manager.get_current_model()
        if current and current.name == preferred:
            return
        if any(model.name == preferred for model in llm_manager.available_models):
            llm_manager.set_model_by_name(preferred)

    def ensure_default(self, llm_manager: UnifiedLLMManager) -> None:
        if not self.default_model:
            return
        current = llm_manager.get_current_model()
        if current and current.name == self.default_model:
            return
        if any(model.name == self.default_model for model in llm_manager.available_models):
            llm_manager.set_model_by_name(self.default_model)

    def apply_overrides(self, overrides: Optional[Dict[str, Any]]) -> None:
        self.default_model = self._base_default_model
        self.task_models = dict(self._base_task_models)
        if not isinstance(overrides, dict):
            return
        default_model = overrides.get("default_model")
        if isinstance(default_model, str) and default_model:
            self.default_model = default_model
        fallback = overrides.get("fallback")
        if isinstance(fallback, dict):
            updated: Dict[str, str] = {}
            for category, model in fallback.items():
                if isinstance(category, str) and isinstance(model, str) and model:
                    updated[category] = model
            if updated:
                self.task_models.update(updated)
