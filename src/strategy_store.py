from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional
from datetime import date


class StrategyStore:
    """Lightweight strategy bias store to influence tool and category priorities."""

    DEFAULT_PATH = Path("logs/strategy.json")

    def __init__(self, path: Optional[Path] = None) -> None:
        self.base_path = path or self.DEFAULT_PATH
        self.path = self._get_daily_path()
        self.data: Dict[str, Any] = self._load()

    def _get_daily_path(self) -> Path:
        """生成按日期分割的日志文件路径"""
        today = date.today()
        if self.base_path.suffix:
            # 有扩展名的文件，如 strategy.json
            stem = self.base_path.stem
            suffix = self.base_path.suffix
            return self.base_path.parent / f"{stem}_{today.strftime('%Y%m%d')}{suffix}"
        else:
            # 无扩展名的目录或文件
            return self.base_path.parent / f"{self.base_path.name}_{today.strftime('%Y%m%d')}"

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
            # 检查是否需要切换到新的日期文件
            current_path = self._get_daily_path()
            if current_path != self.path:
                # 日期已变化，切换到新文件
                self.path = current_path
            
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("w", encoding="utf-8") as handle:
                json.dump(self.data, handle, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def record_outcome(self, tool_name: str, category: Optional[str], success: bool) -> None:
        stats = self.data.setdefault('tool_stats', {}).setdefault(tool_name, {'success': 0, 'failure': 0})
        if success:
            stats['success'] += 1
        else:
            stats['failure'] += 1

        if category:
            bias_map = self.data.setdefault('category_bias', {}).setdefault(category, {'default_bias': 0.0})
            delta = 0.1 if success else -0.08
            bias_map[tool_name] = round(bias_map.get(tool_name, 0.0) + delta, 4)

            if success:
                preferred = self.data.setdefault('category_preferred', {}).setdefault(category, {})
                preferred[tool_name] = preferred.get(tool_name, 0.0) + 1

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
