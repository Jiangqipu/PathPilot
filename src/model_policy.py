from __future__ import annotations

import json
from pathlib import Path
from dataclasses import dataclass
from typing import Dict, Optional, Any, List, Sequence, Iterable, Set

from src.unified_llm_manager import UnifiedLLMManager


@dataclass(slots=True)
class ModelDecision:
    applied: bool
    previous_model: Optional[str]
    new_model: Optional[str]
    reason: Optional[str]


class ModelPolicy:
    """Load per-category model preferences and apply them on demand."""

    DEFAULT_PATH = Path("config/model_policy.json")

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or self.DEFAULT_PATH
        self.data: Dict[str, Dict[str, str]] = self._load()
        self.default_model = self.data.get("default_model")
        self.task_models: Dict[str, str] = self.data.get("task_models", {})
        self.rules: List[Dict[str, Any]] = [
            rule for rule in self.data.get("rules", []) if isinstance(rule, dict)
        ]
        self._base_default_model = self.default_model
        self._base_task_models = dict(self.task_models)
        self._base_rules = [dict(rule) for rule in self.rules]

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

    def apply(
        self,
        category: Optional[str],
        llm_manager: UnifiedLLMManager,
        *,
        features: Optional[Sequence[str]] = None,
    ) -> ModelDecision:
        return self.select_model(category, features or (), llm_manager)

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
        self.rules = [dict(rule) for rule in self._base_rules]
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
        rule_overrides = overrides.get("rules")
        if isinstance(rule_overrides, Iterable):
            normalized_rules: List[Dict[str, Any]] = []
            for entry in rule_overrides:
                if isinstance(entry, dict) and entry.get("model"):
                    normalized_rules.append(dict(entry))
            if normalized_rules:
                self.rules = normalized_rules

    def select_model(
        self,
        category: Optional[str],
        features: Sequence[str],
        llm_manager: UnifiedLLMManager,
    ) -> ModelDecision:
        feature_set: Set[str] = {str(item) for item in features if item}
        current = llm_manager.get_current_model()
        previous_name = current.name if current else None

        target_model: Optional[str] = None
        reason: Optional[str] = None

        for rule in self.rules:
            model_name = rule.get("model")
            if not isinstance(model_name, str) or not model_name:
                continue
            category_rule = rule.get("category")
            if category_rule and category_rule != category:
                continue
            expected_features: Set[str] = set()
            rule_features = rule.get("features")
            if isinstance(rule_features, Iterable):
                expected_features = {str(item) for item in rule_features if item}
                if expected_features and not expected_features.issubset(feature_set):
                    continue
            target_model = model_name
            reason = str(rule.get("reason")) if isinstance(rule.get("reason"), str) else None
            if not reason:
                expected_text = ",".join(sorted(expected_features)) if expected_features else None
                details = []
                if category_rule:
                    details.append(f"类别 {category_rule}")
                if expected_text:
                    details.append("特征 " + expected_text)
                joined = " & ".join(details) if details else "规则匹配"
                reason = f"{joined} → {model_name}"
            break

        if not target_model and category:
            mapped = self.task_models.get(category)
            if isinstance(mapped, str) and mapped:
                target_model = mapped
                reason = f"类别 {category} 使用 {mapped}"

        applied = False

        if target_model and target_model != previous_name:
            if any(model.name == target_model for model in llm_manager.available_models):
                llm_manager.set_model_by_name(target_model)
                new_model = llm_manager.get_current_model()
                if new_model and new_model.name == target_model:
                    applied = True
            else:
                target_model = None
                reason = f"未找到可用模型 {mapped}"

        if not target_model:
            before = llm_manager.get_current_model()
            self.ensure_default(llm_manager)
            after = llm_manager.get_current_model()
            if after and (not before or after.name != before.name):
                applied = True
                target_model = after.name
                if reason:
                    reason = f"{reason}，已回退到默认模型 {after.name}"
                else:
                    reason = f"使用默认模型 {after.name}"
                previous_name = before.name if before else None
            else:
                target_model = after.name if after else previous_name
                reason = reason or (
                    f"保持当前模型 {target_model}" if target_model else "未切换模型"
                )

        return ModelDecision(
            applied=applied,
            previous_model=previous_name,
            new_model=target_model,
            reason=reason,
        )


__all__ = ["ModelPolicy", "ModelDecision"]
