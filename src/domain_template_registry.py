from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Iterable, List, Optional


def _is_iterable(value: Any) -> bool:
    if isinstance(value, (str, bytes)):
        return False
    try:
        iter(value)
    except TypeError:
        return False
    return True


@dataclass(frozen=True)
class RenderedPlan:
    template_id: str
    items: List[Dict[str, Any]]


class DomainTemplateRegistry:
    """加载领域计划模板，并提供条件匹配与占位符渲染能力。"""

    DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "domain_templates.json"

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
    # Public API
    # ------------------------------------------------------------------
    def domains(self) -> Iterable[str]:
        self._ensure_fresh()
        return list(self._payload.keys())

    def templates_for(self, domain: str) -> List[Dict[str, Any]]:
        self._ensure_fresh()
        entry = self._payload.get(domain)
        if isinstance(entry, dict):
            templates = entry.get("templates")
            if isinstance(templates, list):
                return [tmpl for tmpl in templates if isinstance(tmpl, dict)]
        return []

    def render(self, domain: str, analysis: Dict[str, Any], session: Dict[str, Any]) -> List[RenderedPlan]:
        context = self._build_context(analysis, session)
        rendered: List[RenderedPlan] = []
        for template in self.templates_for(domain):
            template_id = str(template.get("id") or f"{domain}:{len(rendered)}")
            conditions = template.get("conditions") if isinstance(template.get("conditions"), dict) else {}
            if not self._match_conditions(conditions, context):
                continue
            plan_items = []
            for spec in template.get("plan", []) or []:
                if not isinstance(spec, dict):
                    continue
                rendered_item = self._render_plan_item(spec, context)
                if rendered_item:
                    plan_items.append(rendered_item)
            if plan_items:
                rendered.append(RenderedPlan(template_id=template_id, items=plan_items))
        return rendered

    # ------------------------------------------------------------------
    def tool_type_mapping(self) -> Dict[str, str]:
        """扫描模板以提取 tool->plan_type 对应关系。"""
        self._ensure_fresh()
        mapping: Dict[str, str] = {}
        for domain in self.domains():
            for template in self.templates_for(domain):
                plans = template.get("plan")
                if not isinstance(plans, list):
                    continue
                for spec in plans:
                    if not isinstance(spec, dict):
                        continue
                    tool = spec.get("tool")
                    metadata = spec.get("metadata") if isinstance(spec.get("metadata"), dict) else {}
                    plan_type = metadata.get("type") if isinstance(metadata, dict) else None
                    if tool and plan_type and tool not in mapping:
                        mapping[str(tool)] = str(plan_type)
        return mapping

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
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

    def _build_context(self, analysis: Dict[str, Any], session: Dict[str, Any]) -> Dict[str, Any]:
        slots = analysis.get("slots") if isinstance(analysis, dict) else {}
        if not isinstance(slots, dict):
            slots = {}
        return {
            "analysis": analysis or {},
            "slots": slots,
            "session": session or {},
            "features": analysis.get("features") if isinstance(analysis, dict) else [],
        }

    def _match_conditions(self, conditions: Dict[str, Any], context: Dict[str, Any]) -> bool:
        analysis = context.get("analysis", {}) if isinstance(context, dict) else {}
        slots = context.get("slots", {}) if isinstance(context, dict) else {}
        session = context.get("session", {}) if isinstance(context, dict) else {}
        features = context.get("features", []) if isinstance(context, dict) else []

        category = analysis.get("category") if isinstance(analysis, dict) else None
        original_query = analysis.get("original_query", "") if isinstance(analysis, dict) else ""

        category_in = conditions.get("category_in")
        if isinstance(category_in, list) and category not in category_in:
            return False

        query_keywords = conditions.get("query_keywords")
        if isinstance(query_keywords, list):
            if not all(isinstance(keyword, str) and keyword in original_query for keyword in query_keywords):
                return False

        feature_keywords = conditions.get("feature_keywords")
        if isinstance(feature_keywords, list) and feature_keywords:
            feature_hit = False
            for feat in features or []:
                if not isinstance(feat, str):
                    continue
                if any(token in feat for token in feature_keywords):
                    feature_hit = True
                    break
            if not feature_hit:
                return False

        all_slots = conditions.get("all_slots")
        if isinstance(all_slots, list):
            for slot_name in all_slots:
                if not slots.get(slot_name):
                    return False

        any_slots = conditions.get("any_slots")
        if isinstance(any_slots, list) and any_slots:
            if not any(slots.get(slot_name) for slot_name in any_slots):
                return False

        session_present = conditions.get("session_present")
        if isinstance(session_present, list):
            for path in session_present:
                if self._resolve_session_path(path, session) is None:
                    return False

        session_missing = conditions.get("session_missing")
        if isinstance(session_missing, list):
            for path in session_missing:
                if self._resolve_session_path(path, session) is not None:
                    return False

        return True

    def _render_plan_item(self, spec: Dict[str, Any], context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        rendered: Dict[str, Any] = {}
        for key, value in spec.items():
            if key == "args" and isinstance(value, dict):
                rendered_args: Dict[str, Any] = {}
                for arg_key, arg_value in value.items():
                    resolved = self._render_value(arg_value, context)
                    if resolved is not None:
                        rendered_args[arg_key] = resolved
                rendered[key] = rendered_args
            else:
                rendered[key] = self._render_value(value, context)
        return rendered

    def _render_value(self, value: Any, context: Dict[str, Any]) -> Any:
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed.startswith("{{") and trimmed.endswith("}}"):  # 表达式
                expr = trimmed[2:-2].strip()
                return self._evaluate_expression(expr, context)
            return value
        if isinstance(value, list):
            return [self._render_value(item, context) for item in value]
        if isinstance(value, dict):
            return {k: self._render_value(v, context) for k, v in value.items()}
        return value

    def _evaluate_expression(self, expr: str, context: Dict[str, Any]) -> Any:
        segments = [part.strip() for part in expr.split("|") if part.strip()]
        if not segments:
            return None
        value = self._resolve_atom(segments[0], context)
        for segment in segments[1:]:
            if ":" in segment:
                name, arg = segment.split(":", 1)
                name = name.strip()
                arg = arg.strip()
            else:
                name, arg = segment.strip(), None
            value = self._apply_filter(name, value, arg, context)
        return value

    def _resolve_atom(self, atom: str, context: Dict[str, Any]) -> Any:
        if not atom:
            return None
        if atom in {"True", "False"}:
            return atom == "True"
        if atom.isdigit():
            return int(atom)
        if atom.replace(".", "", 1).isdigit():
            try:
                return float(atom)
            except ValueError:
                pass
        if atom.startswith(') and atom.endswith('):
            return atom[1:-1]
        if atom.startswith(") and atom.endswith("):
            return atom[1:-1]
        return self._resolve_path(atom, context)

    def _apply_filter(self, name: str, value: Any, arg: Optional[str], context: Dict[str, Any]) -> Any:
        if name == "city":
            return self._sanitize_city(value)
        if name == "has_city":
            return bool(self._sanitize_city(value))
        if name == "fallback":
            if value:
                return value
            fallback_value = self._resolve_atom(arg or "", context)
            return fallback_value
        if name == "join":
            separator = ","
            if arg:
                resolved = self._resolve_atom(arg, context)
                if resolved is not None:
                    separator = str(resolved)
            if not value:
                return ""
            if not _is_iterable(value):
                return str(value)
            return separator.join(str(item) for item in value if item)
        return value

    def _resolve_path(self, path: str, context: Dict[str, Any]) -> Any:
        if not path:
            return None
        cursor: Any = context
        for token in path.split("."):
            token = token.strip()
            if not token:
                return None
            if isinstance(cursor, dict):
                cursor = cursor.get(token)
            else:
                cursor = getattr(cursor, token, None)
            if cursor is None:
                return None
        return cursor

    def _resolve_session_path(self, path: str, session: Dict[str, Any]) -> Any:
        if not isinstance(session, dict):
            return None
        direct = self._resolve_path(path, session)
        if direct is not None:
            return direct
        return self._resolve_path(f"session.{path}", {"session": session})

    @staticmethod
    def _sanitize_city(value: Any) -> Optional[str]:
        if not value:
            return None
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("市") and len(text) > 1:
            return text[:-1]
        return text


_global_registry: Optional[DomainTemplateRegistry] = None


def get_domain_template_registry() -> DomainTemplateRegistry:
    global _global_registry
    if _global_registry is None:
        _global_registry = DomainTemplateRegistry()
    return _global_registry


__all__ = ["DomainTemplateRegistry", "RenderedPlan", "get_domain_template_registry"]
