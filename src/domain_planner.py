from __future__ import annotations
import importlib
import json
import os
from typing import Any, Dict, List, Tuple

from src.domains.base.subgraph import PlanProvider

DEFAULT_CONFIG_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', 'config', 'domains.json')
)

class DomainPlanner:
    def __init__(self, config_path: str | None = None) -> None:
        self._config_path = config_path or DEFAULT_CONFIG_PATH
        self._registry: Dict[str, PlanProvider] = {}
        self._load_config()

    def _load_config(self) -> None:
        self._cfg = {}
        try:
            if os.path.exists(self._config_path):
                with open(self._config_path, 'r', encoding='utf-8') as f:
                    self._cfg = json.load(f) or {}
        except Exception:
            self._cfg = {}
        domains = (self._cfg.get('domains') or {}) if isinstance(self._cfg, dict) else {}
        if not domains:
            domains = {
                'location': {'enabled': True, 'priority': 110},
                'geo': {'enabled': True, 'priority': 100},
                'routing': {'enabled': True, 'priority': 90},
                'transit': {'enabled': True, 'priority': 90},
                'hotel': {'enabled': True, 'priority': 80},
                'tickets': {'enabled': True, 'priority': 70},
                'weather': {'enabled': True, 'priority': 60},
            }
        self._registry.clear()
        for name, meta in domains.items():
            if not (isinstance(meta, dict) and meta.get('enabled', True)):
                continue
            mod_path = f'src.domains.{name}.subgraph'
            try:
                mod = importlib.import_module(mod_path)
                # assume only one class deriving PlanProvider
                provider_cls = next((getattr(mod, attr) for attr in dir(mod) if hasattr(getattr(mod, attr), 'produce_plan') and hasattr(getattr(mod, attr), 'can_handle')))
                provider = provider_cls()  # type: ignore
                self._registry[name] = provider
            except Exception:
                continue

    def plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Tuple[str, float, str]]]:
        matches: List[Tuple[str, float, str]] = []
        for name, provider in self._registry.items():
            try:
                score, reason = provider.can_handle(analysis, state)
            except Exception:
                score, reason = 0.0, 'error-can_handle'
            if score > float(self._cfg.get('min_score', 0.5)):
                matches.append((name, score, reason))
        # sort by score desc, then by config priority if any
        matches.sort(key=lambda x: (-x[1], -int((self._cfg.get('domains', {}).get(x[0], {}) or {}).get('priority', 0))))
        plan: List[Dict[str, Any]] = []
        for name, _, _ in matches:
            provider = self._registry.get(name)
            if not provider:
                continue
            try:
                items = provider.produce_plan(analysis, state) or []
            except Exception:
                items = []
            # 标注来源
            for it in items:
                md = it.setdefault('metadata', {})
                md.setdefault('source', f'subgraph:{name}')
            plan.extend(items)
        return plan, matches
