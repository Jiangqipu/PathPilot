from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional


class StrategyStore:
    """Lightweight strategy bias store to influence tool and category priorities."""

    DEFAULT_PATH = Path("logs/strategy.json")

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or self.DEFAULT_PATH
        self.data: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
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


    def _persist(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("w", encoding="utf-8") as handle:
                json.dump(self.data, handle, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def record_outcome(self, tool_name: str, category: Optional[str], success: bool, confidence: float) -> None:
        if confidence is None:
            confidence = 0.0
        stats = self.data.setdefault("tool_stats", {}).setdefault(tool_name, {"success": 0, "failure": 0, "avg_confidence": 0.0})
        total_runs = stats["success"] + stats["failure"]
        if total_runs >= 0:
            stats["avg_confidence"] = round(((stats["avg_confidence"] * total_runs) + confidence) / (total_runs + 1), 4)
        if success:
            stats["success"] += 1
        else:
            stats["failure"] += 1

        if category:
            bias_map = self.data.setdefault("category_bias", {}).setdefault(category, {"default_bias": 0.0})
            delta = round(confidence * (0.05 if success else -0.03), 4)
            bias_map[tool_name] = round(bias_map.get(tool_name, 0.0) + delta, 4)

            if success:
                preferred = self.data.setdefault("category_preferred", {}).setdefault(category, {})
                preferred[tool_name] = round(preferred.get(tool_name, 0.0) + confidence * 0.05, 4)

        self._persist()

    def tool_bias(self, tool_name: str, category: Optional[str] = None) -> float:
        bias = 0.0
        tool_bias_map = self.data.get("tool_bias", {})
        if isinstance(tool_bias_map, dict):
            bias += float(tool_bias_map.get(tool_name, 0.0))
        if category:
            cat_map = self.data.get("category_bias", {})
            if isinstance(cat_map, dict):
                entry = cat_map.get(category)
                if isinstance(entry, dict):
                    bias += float(entry.get(tool_name, entry.get("default_bias", 0.0)))
        return bias

    def preferred_tools(self, category: Optional[str]) -> Dict[str, float]:
        result: Dict[str, float] = {}
        if not category:
            return result
        cat_pref = self.data.get("category_preferred", {})
        if isinstance(cat_pref, dict):
            prefs = cat_pref.get(category)
            if isinstance(prefs, dict):
                for tool, value in prefs.items():
                    try:
                        result[tool] = float(value)
                    except (TypeError, ValueError):
                        continue
        return result
