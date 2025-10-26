from __future__ import annotations

import importlib
import json
import os
from dataclasses import dataclass
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple, Type

from src.domains.base.subgraph import PlanProvider
from src.domain_template_registry import DomainTemplateRegistry, RenderedPlan, get_domain_template_registry

DEFAULT_CONFIG_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "config", "domains.json")
)


@dataclass
class _DomainSpec:
    name: str
    module: str
    provider_name: Optional[str]
    priority: int


class DomainPlanner:
    def __init__(self, config_path: str | None = None) -> None:
        self._config_path = config_path or DEFAULT_CONFIG_PATH
        self._registry: Dict[str, PlanProvider] = {}
        self._cfg: Dict[str, Any] = {}
        self._domain_specs: Dict[str, _DomainSpec] = {}
        self._template_registry: DomainTemplateRegistry = get_domain_template_registry()
        base_cfg = self._safe_load_config()
        if not isinstance(base_cfg.get("domains"), dict) or not base_cfg.get("domains"):
            base_cfg["domains"] = self._default_domains()
        self._base_cfg = deepcopy(base_cfg)
        self._apply_config(deepcopy(self._base_cfg))

    # ------------------------------------------------------------------
    def _apply_config(self, cfg: Dict[str, Any]) -> None:
        self._cfg = cfg
        domains_cfg = cfg.get("domains") if isinstance(cfg.get("domains"), dict) else {}
        if not domains_cfg:
            domains_cfg = self._default_domains()
            self._cfg["domains"] = domains_cfg
        self._registry.clear()
        self._domain_specs.clear()
        for name, meta in domains_cfg.items():
            if not self._is_enabled(meta):
                continue
            spec = self._to_spec(name, meta)
            provider = self._instantiate_provider(spec)
            if provider is None:
                continue
            self._domain_specs[name] = spec
            self._registry[name] = provider

    def apply_overrides(self, overrides: Optional[Dict[str, Any]]) -> None:
        cfg = deepcopy(self._base_cfg)
        domains_section = cfg.setdefault("domains", {})
        if not isinstance(domains_section, dict):
            domains_section = self._default_domains()
            cfg["domains"] = domains_section

        if overrides and isinstance(overrides, dict):
            default_priority = overrides.get("default_priority")
            if isinstance(default_priority, dict):
                for name, value in default_priority.items():
                    if name in domains_section and isinstance(value, (int, float)):
                        domains_section[name]["priority"] = int(value)

            specific = overrides.get("overrides")
            if isinstance(specific, dict):
                for name, meta in specific.items():
                    if not isinstance(meta, dict):
                        continue
                    target = domains_section.setdefault(name, {"enabled": True, "priority": 0})
                    for key, value in meta.items():
                        target[key] = value

            min_score = overrides.get("min_score")
            if isinstance(min_score, (int, float)):
                cfg["min_score"] = float(min_score)

        self._apply_config(cfg)

    # ------------------------------------------------------------------
    def _safe_load_config(self) -> Dict[str, Any]:
        cfg: Dict[str, Any] = {}
        try:
            if os.path.exists(self._config_path):
                with open(self._config_path, "r", encoding="utf-8") as handle:
                    cfg = json.load(handle) or {}
        except Exception:
            cfg = {}
        return cfg

    def _default_domains(self) -> Dict[str, Dict[str, Any]]:
        return {
            "location": {
                "enabled": True,
                "priority": 110,
                "module": "src.domains.location.subgraph",
                "provider": "LocationSubgraph",
            },
            "geo": {
                "enabled": True,
                "priority": 100,
                "module": "src.domains.geo.subgraph",
                "provider": "GeoSubgraph",
            },
            "routing": {
                "enabled": True,
                "priority": 90,
                "module": "src.domains.routing.subgraph",
                "provider": "RoutingSubgraph",
            },
            "transit": {
                "enabled": True,
                "priority": 90,
                "module": "src.domains.transit.subgraph",
                "provider": "TransitSubgraph",
            },
            "hotel": {
                "enabled": True,
                "priority": 80,
                "module": "src.domains.hotel.subgraph",
                "provider": "HotelSubgraph",
            },
            "tickets": {
                "enabled": True,
                "priority": 70,
                "module": "src.domains.tickets.subgraph",
                "provider": "TicketsSubgraph",
            },
            "weather": {
                "enabled": True,
                "priority": 60,
                "module": "src.domains.weather.subgraph",
                "provider": "WeatherSubgraph",
            },
        }

    def _is_enabled(self, meta: Any) -> bool:
        return bool(isinstance(meta, dict) and meta.get("enabled", True))

    def _to_spec(self, name: str, meta: Dict[str, Any]) -> _DomainSpec:
        module = str(meta.get("module") or f"src.domains.{name}.subgraph")
        provider_name = meta.get("provider")
        priority = int(meta.get("priority", 0))
        return _DomainSpec(name=name, module=module, provider_name=provider_name, priority=priority)

    def _instantiate_provider(self, spec: _DomainSpec) -> Optional[PlanProvider]:
        try:
            module = importlib.import_module(spec.module)
        except Exception:
            return None

        candidates: List[Type[PlanProvider]] = []
        if spec.provider_name:
            attr = getattr(module, spec.provider_name, None)
            if isinstance(attr, type) and issubclass(attr, PlanProvider):
                candidates.append(attr)
        if not candidates:
            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if isinstance(attr, type) and issubclass(attr, PlanProvider) and attr is not PlanProvider:
                    candidates.append(attr)
        for provider_cls in candidates:
            try:
                return provider_cls()
            except Exception:
                continue
        return None

    def _domain_priority(self, name: str) -> int:
        domains_cfg = self._cfg.get("domains", {})
        if isinstance(domains_cfg, dict):
            meta = domains_cfg.get(name)
            if isinstance(meta, dict):
                value = meta.get("priority")
                if isinstance(value, (int, float)):
                    return int(value)
                try:
                    return int(value)
                except (TypeError, ValueError):
                    pass
        spec = self._domain_specs.get(name)
        return spec.priority if spec else 0

    # ------------------------------------------------------------------
    def plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Tuple[str, float, str]]]:
        matches: List[Tuple[str, float, str]] = []
        min_score = float(self._cfg.get("min_score", 0.5) or 0.5)
        for name, provider in self._registry.items():
            try:
                score, reason = provider.can_handle(analysis, state)
            except Exception:
                score, reason = 0.0, "error-can_handle"
            if score > min_score:
                matches.append((name, score, reason))

        matches.sort(key=lambda item: (-item[1], -self._domain_priority(item[0])))

        plan: List[Dict[str, Any]] = []
        for name, _, _ in matches:
            provider = self._registry.get(name)
            if not provider:
                continue
            try:
                items = provider.produce_plan(analysis, state) or []
            except Exception:
                items = []
            for it in items:
                md = it.setdefault("metadata", {})
                md.setdefault("source", f"subgraph:{name}")
            plan.extend(items)
            plan.extend(self._render_template_plan(name, analysis, state))
        return plan, matches

    # ------------------------------------------------------------------
    def _render_template_plan(self, domain: str, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        session_ctx: Dict[str, Any] = {}
        if isinstance(state, dict):
            raw_session = state.get("session_context")
            if isinstance(raw_session, dict):
                session_ctx = raw_session
        try:
            rendered: List[RenderedPlan] = self._template_registry.render(domain, analysis or {}, session_ctx or {})
        except Exception:
            return []

        plan_items: List[Dict[str, Any]] = []
        for block in rendered:
            for item in block.items:
                if not isinstance(item, dict):
                    continue
                entry = dict(item)
                metadata = entry.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                metadata.setdefault("source", f"template:{domain}")
                metadata.setdefault("template_id", block.template_id)
                entry["metadata"] = metadata
                plan_items.append(entry)
        return plan_items
