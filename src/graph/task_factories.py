from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Set
import re

from src.graph.task_types import DomainTaskResult, TaskBuildContext, TaskCoroutine


# ---------------------------------------------------------------------------
# Common helpers
# ---------------------------------------------------------------------------

def _split_tool_name(tool_full_name: str) -> tuple[str, str]:
    if "__" in tool_full_name:
        server, tool = tool_full_name.split("__", 1)
        return server, tool
    return tool_full_name, tool_full_name


def _normalize_city(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    txt = str(value).strip()
    if txt.endswith("市") and len(txt) > 1:
        return txt[:-1]
    return txt or None


def _norm_city(value: Optional[str]) -> Optional[str]:
    return _normalize_city(value)


def _extract_city(entry: Optional[Dict[str, Any]]) -> Optional[str]:
    if not isinstance(entry, dict):
        return None
    for key in ("city", "cityname", "district", "adname", "pname"):
        raw = entry.get(key)
        norm = _normalize_city(raw) if raw else None
        if norm:
            return norm
    return None


def _normalize_string_set(values: Any) -> Set[str]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, Sequence):
        return set()
    normalized: Set[str] = set()
    for item in values:
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned:
                normalized.add(cleaned)
    return normalized


def _select_plan_item(
    plan_snapshot: Sequence[Dict[str, Any]],
    plan_types: Set[str],
    tools: Set[str],
    allowed_status: Set[str],
) -> Optional[Dict[str, Any]]:
    best: Optional[Dict[str, Any]] = None
    best_score = float("-inf")
    for item in plan_snapshot or []:
        if not isinstance(item, dict):
            continue
        status = item.get("status") or "pending"
        if allowed_status and status not in allowed_status:
            continue
        tool_name = item.get("tool")
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        plan_type = metadata.get("type") if isinstance(metadata, dict) else None
        if plan_types and plan_type not in plan_types:
            continue
        if tools and tool_name not in tools:
            continue
        priority = item.get("adjusted_priority", item.get("priority", 0.0))
        try:
            score = float(priority or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        if best is None or score > best_score:
            best = item
            best_score = score
    return best


# ---------------------------------------------------------------------------
# Generic plan supervisor task
# ---------------------------------------------------------------------------


def build_plan_supervisor_task(ctx: TaskBuildContext) -> Optional[TaskCoroutine]:
    plan_snapshot = ctx.plan_snapshot or []
    static_cfg = ctx.static_config or {}
    runtime_cfg = ctx.runtime_config or {}

    plan_types = _normalize_string_set(runtime_cfg.get("plan_types") or static_cfg.get("plan_types"))
    tools = _normalize_string_set(runtime_cfg.get("tools") or static_cfg.get("tools"))
    if not plan_types and not tools:
        return None

    include_failed = bool(runtime_cfg.get("include_failed", static_cfg.get("include_failed", False)))
    allowed_status = {ctx.plan_manager.STATUS_PENDING}
    if include_failed:
        allowed_status.add(ctx.plan_manager.STATUS_FAILED)

    candidate = _select_plan_item(plan_snapshot, plan_types, tools, allowed_status)
    if not candidate:
        return None

    tool_name = candidate.get("tool")
    if not tool_name:
        return None

    args = dict(candidate.get("args") or {})
    metadata = candidate.get("metadata") if isinstance(candidate.get("metadata"), dict) else {}
    plan_type = metadata.get("type") if isinstance(metadata, dict) else None
    label = runtime_cfg.get("log_label") or static_cfg.get("log_label") or plan_type or ctx.name
    session_keys = runtime_cfg.get("session_keys") or static_cfg.get("session_keys") or []

    def _session_patch() -> Dict[str, Any]:
        patch: Dict[str, Any] = {}
        if not isinstance(session_keys, Sequence):
            return patch
        for key in session_keys:
            if not isinstance(key, str):
                continue
            value = ctx.session_ctx.get(key)
            if value is not None:
                patch[key] = value
        return patch

    async def runner() -> DomainTaskResult:
        logs: List[str] = [f"--- 🛰️ [子图] {label} ---"]
        try:
            server, tool = _split_tool_name(tool_name)
            arg_preview = ctx.plan_manager._format_args(args)  # type: ignore[attr-defined]
            logs.append(f"  -> 调用: {tool_name} {arg_preview}")
            raw = await ctx.mcp_manager.call_tool(server, tool, args)
            merged = await ctx.tool_runtime.post_process(
                tool_name,
                args,
                raw,
                ctx.session_ctx,
                metadata if isinstance(metadata, dict) else {},
            )
            payload = merged if isinstance(merged, dict) else {}
            success = bool(payload.get("success"))
            logs.append("  -> 状态: 成功" if success else "  -> 状态: 失败")
            result_metadata = {
                "type": plan_type or static_cfg.get("result_type") or ctx.name,
                "source": metadata.get("source") if isinstance(metadata, dict) else None,
                "subgraph": ctx.name,
                "priority": candidate.get("priority"),
            }
            return DomainTaskResult(
                name=ctx.name,
                status="succeeded" if success else "failed",
                tool=tool_name,
                args=args,
                payload=payload,
                metadata=result_metadata,
                logs=logs,
                session_patch=_session_patch(),
            )
        except Exception as exc:  # pragma: no cover
            logs.append(f"  -> 调用失败: {exc!r}")
            result_metadata = {
                "type": plan_type or static_cfg.get("result_type") or ctx.name,
                "source": metadata.get("source") if isinstance(metadata, dict) else None,
                "subgraph": ctx.name,
            }
            return DomainTaskResult(
                name=ctx.name,
                status="failed",
                tool=tool_name,
                args=args,
                payload={"success": False, "error": str(exc)},
                metadata=result_metadata,
                logs=logs,
                session_patch=_session_patch(),
            )

    return runner()


# ---------------------------------------------------------------------------
# Transit task
# ---------------------------------------------------------------------------

def build_transit_task(ctx: TaskBuildContext) -> Optional[TaskCoroutine]:
    analysis = ctx.analysis or {}
    session_ctx = ctx.session_ctx or {}
    static_cfg = ctx.static_config or {}
    runtime_cfg = ctx.runtime_config or {}

    features = analysis.get("features") or []
    category = analysis.get("category")
    query = analysis.get("original_query", "")

    feature_keywords: Sequence[str] = static_cfg.get("feature_keywords") or ["公交", "地铁", "公共交通"]
    category_hints: Sequence[str] = static_cfg.get("category_hints") or ["route", "travel_itinerary", "transit"]

    signal = False
    try:
        signal = any(isinstance(f, str) and any(k in f for k in feature_keywords) for f in features)
    except Exception:
        signal = False
    if not signal and isinstance(query, str):
        signal = any(k in query for k in feature_keywords)
    if not signal and isinstance(category, str):
        signal = category in category_hints

    geo_cache = session_ctx.get("geo_cache", {}) if isinstance(session_ctx, dict) else {}

    def _match_entry(*keys: Optional[str]) -> Optional[Dict[str, Any]]:
        if not isinstance(geo_cache, dict):
            return None
        for key in keys:
            if isinstance(key, str) and key in geo_cache:
                entry = geo_cache.get(key)
                if isinstance(entry, dict):
                    return entry
        return None

    def _city_by_location(loc: Optional[str]) -> Optional[str]:
        if not loc or not isinstance(geo_cache, dict):
            return None
        for value in geo_cache.values():
            if isinstance(value, dict) and value.get("location") == loc:
                city = value.get("city")
                if city:
                    return city
        return None

    origin_entry = geo_cache.get("origin") if isinstance(geo_cache, dict) else {}
    dest_entry = geo_cache.get("destination") if isinstance(geo_cache, dict) else {}
    slots = analysis.get("slots", {}) if isinstance(analysis, dict) else {}
    origin_loc = origin_entry.get("location") if isinstance(origin_entry, dict) else None
    dest_loc = dest_entry.get("location") if isinstance(dest_entry, dict) else None
    if not origin_entry:
        origin_entry = _match_entry(slots.get("origin"), slots.get("origin_address"), slots.get("origin_poi"))
    if not dest_entry:
        dest_entry = _match_entry(slots.get("destination"), slots.get("destination_address"), slots.get("destination_poi"))
    if not origin_loc and isinstance(origin_entry, dict):
        origin_loc = origin_entry.get("location")
    if not dest_loc and isinstance(dest_entry, dict):
        dest_loc = dest_entry.get("location")
    if not origin_loc:
        origin_loc = slots.get("origin_location") if isinstance(slots.get("origin_location"), str) else None
    if not dest_loc:
        dest_loc = slots.get("destination_location") if isinstance(slots.get("destination_location"), str) else None

    if not signal:
        return None

    origin_city_norm = _normalize_city(slots.get("origin_city") or slots.get("city"))
    dest_city_norm = _normalize_city(slots.get("destination_city"))

    if not origin_city_norm:
        origin_city_norm = _extract_city(origin_entry)
    if not dest_city_norm:
        dest_city_norm = _extract_city(dest_entry)

    city_candidates: List[tuple[str, str, str, Dict[str, Any]]] = []
    if isinstance(geo_cache, dict):
        for key, value in geo_cache.items():
            if not isinstance(value, dict):
                continue
            loc = value.get("location")
            city_norm = _extract_city(value)
            if loc and city_norm:
                city_candidates.append((str(key), city_norm, loc, value))

    if not origin_entry and city_candidates:
        for key, city_norm, loc, entry in city_candidates:
            if key in {"origin", "start", "from"}:
                origin_entry = entry
                origin_loc = origin_loc or loc
                origin_city_norm = origin_city_norm or city_norm
                break
        if not origin_entry and city_candidates:
            key, city_norm, loc, entry = city_candidates[0]
            origin_entry = entry
            origin_loc = origin_loc or loc
            origin_city_norm = origin_city_norm or city_norm

    if not dest_entry and city_candidates:
        for key, city_norm, loc, entry in city_candidates:
            if key in {"destination", "dest", "to"}:
                dest_entry = entry
                dest_loc = dest_loc or loc
                dest_city_norm = dest_city_norm or city_norm
                break
    if not dest_entry and len(city_candidates) >= 2:
        for key, city_norm, loc, entry in city_candidates:
            if entry is origin_entry:
                continue
            dest_entry = entry
            dest_loc = dest_loc or loc
            dest_city_norm = dest_city_norm or city_norm
            break

    if not origin_city_norm:
        origin_city_norm = _extract_city(origin_entry)
    if not dest_city_norm:
        dest_city_norm = _extract_city(dest_entry)

    if not origin_city_norm and origin_loc:
        origin_city_norm = _normalize_city(_city_by_location(origin_loc))
    if not dest_city_norm and dest_loc:
        dest_city_norm = _normalize_city(_city_by_location(dest_loc))

    if origin_city_norm and dest_city_norm and origin_city_norm != dest_city_norm:
        try:
            if isinstance(session_ctx, dict):
                notes = session_ctx.setdefault("transit_notes", [])
                if isinstance(notes, list):
                    message = f"跨城市公交规划已跳过：{origin_city_norm} → {dest_city_norm}"
                    if message not in notes:
                        notes.append(message)
        except Exception:
            pass
        return None

    args: Dict[str, Any] = {}
    if origin_loc:
        args["origin"] = origin_loc
    if dest_loc:
        args["destination"] = dest_loc
    if not (args.get("origin") and args.get("destination")):
        return None
    if origin_city_norm:
        args["city"] = origin_city_norm
    if dest_city_norm:
        args["cityd"] = dest_city_norm

    tool_name = static_cfg.get("tool") or "amap__maps_direction_transit_integrated"
    server, tool = _split_tool_name(tool_name)
    metadata_type = runtime_cfg.get("type") or static_cfg.get("result_type") or "transit"
    metadata_source = runtime_cfg.get("source") or static_cfg.get("source") or "subgraph"

    async def runner() -> DomainTaskResult:
        logs: List[str] = ["--- 🚦 [子图] 公交路径 ---"]
        try:
            raw = await ctx.mcp_manager.call_tool(server, tool, args)
            merged = await ctx.tool_runtime.post_process(
                tool_name,
                args,
                raw,
                session_ctx,
                {"type": metadata_type, "source": metadata_source},
            )
        except Exception as exc:
            logs.append(f"  -> 调用失败: {exc!r}")
            return DomainTaskResult(
                name=ctx.name,
                status="failed",
                tool=tool_name,
                args=args,
                payload={"success": False, "error": str(exc)},
                metadata={"type": metadata_type, "source": metadata_source, "subgraph": ctx.name},
                logs=logs,
            )

        success = bool(isinstance(merged, dict) and merged.get("success"))
        logs.append("  -> 状态: 成功" if success else "  -> 状态: 失败")
        payload = merged if isinstance(merged, dict) else {}
        return DomainTaskResult(
            name=ctx.name,
            status="succeeded" if success else "failed",
            tool=tool_name,
            args=args,
            payload=payload,
            metadata={"type": metadata_type, "source": metadata_source, "subgraph": ctx.name},
            logs=logs,
        )

    return runner()


# ---------------------------------------------------------------------------
# Ticket task
# ---------------------------------------------------------------------------

def build_tickets_task(ctx: TaskBuildContext) -> Optional[TaskCoroutine]:
    analysis = ctx.analysis or {}
    session_ctx = ctx.session_ctx or {}
    static_cfg = ctx.static_config or {}
    runtime_cfg = ctx.runtime_config or {}

    slots = analysis.get("slots", {}) if isinstance(analysis, dict) else {}
    date = slots.get("target_date") or slots.get("date")
    if not date:
        return None

    station_map_raw = session_ctx.get("station_codes", {}) if isinstance(session_ctx, dict) else {}
    tickets_state = session_ctx.get("tickets_state", {}) if isinstance(session_ctx, dict) else {}
    if not isinstance(station_map_raw, dict):
        station_map_raw = {}
    if not isinstance(tickets_state, dict):
        tickets_state = {}

    normalized_lookup: Dict[str, str] = {}

    def _looks_like_station_code(raw: Any) -> Optional[str]:
        if not isinstance(raw, str):
            return None
        code = raw.strip().upper()
        if not code:
            return None
        if not re.fullmatch(r"[A-Z0-9]{2,6}", code):
            return None
        return code

    def _record_mapping(name: Optional[str], code: Optional[str]) -> None:
        if not isinstance(name, str) or not code:
            return
        normalized_lookup.setdefault(name, code)
        norm = _norm_city(name)
        if norm and norm not in normalized_lookup:
            normalized_lookup[norm] = code

    for key, value in station_map_raw.items():
        if not isinstance(key, str) or value is None:
            continue

        code = _looks_like_station_code(value)
        if code:
            _record_mapping(key, code)
            continue

        if isinstance(value, dict):
            primary_code: Optional[str] = None
            candidate = _looks_like_station_code(value.get("station_code") or value.get("code"))
            if candidate:
                primary_code = candidate
                _record_mapping(key, candidate)
            for sub_key, sub_value in value.items():
                if not isinstance(sub_key, str):
                    continue
                sub_code = _looks_like_station_code(sub_value)
                if not sub_code and isinstance(sub_value, dict):
                    sub_code = _looks_like_station_code(sub_value.get("station_code") or sub_value.get("code"))
                if sub_code:
                    _record_mapping(sub_key, sub_code)
                    if not primary_code:
                        primary_code = sub_code
            if primary_code and key not in normalized_lookup:
                _record_mapping(key, primary_code)
            continue

        if isinstance(value, list):
            primary_code: Optional[str] = None
            for item in value:
                if not isinstance(item, dict):
                    continue
                name = item.get("station_name") or item.get("name") or item.get("station")
                sub_code = _looks_like_station_code(item.get("station_code") or item.get("code"))
                if sub_code and isinstance(name, str):
                    _record_mapping(name, sub_code)
                    if not primary_code:
                        primary_code = sub_code
            if primary_code:
                _record_mapping(key, primary_code)

    if not normalized_lookup:
        return None

    geo_cache = session_ctx.get("geo_cache", {}) if isinstance(session_ctx, dict) else {}

    def _extend_geo_candidates(slot_label: str, candidates: List[str]) -> None:
        if not isinstance(geo_cache, dict):
            return
        slot_value = slots.get(slot_label)
        slot_addr = slots.get(f"{slot_label}_address")
        possible_keys: List[str] = []
        for candidate in (slot_label, slot_value, slot_addr):
            if isinstance(candidate, str) and candidate and candidate not in possible_keys:
                possible_keys.append(candidate)
        for key in possible_keys:
            if not key:
                continue
            entry = geo_cache.get(key)
            if isinstance(entry, dict):
                for field in ("city", "cityname", "pname", "adname", "district", "name", "address"):
                    value = entry.get(field)
                    if isinstance(value, str):
                        candidates.append(value)
        if isinstance(slot_value, str):
            for entry in geo_cache.values():
                if not isinstance(entry, dict):
                    continue
                match_name = entry.get("name") or ""
                match_addr = entry.get("address") or ""
                if (
                    (isinstance(match_name, str) and (slot_value in match_name or match_name in slot_value))
                    or (isinstance(match_addr, str) and (slot_value in match_addr or match_addr in slot_value))
                ):
                    for field in ("city", "cityname", "pname", "adname", "district", "name", "address"):
                        value = entry.get(field)
                        if isinstance(value, str):
                            candidates.append(value)

    dest_candidates: List[str] = [
        "destination",
        slots.get("destination"),
        slots.get("destination_city"),
        slots.get("destination_address"),
        slots.get("hotel_target"),
    ]
    _extend_geo_candidates("destination", dest_candidates)
    dest_geo = geo_cache.get("destination") if isinstance(geo_cache, dict) else {}
    if isinstance(dest_geo, dict):
        dest_candidates.extend([dest_geo.get("city"), dest_geo.get("district"), dest_geo.get("name")])
    dedup_dest: List[str] = []
    seen_dest: Set[str] = set()
    for cand in dest_candidates:
        if not cand:
            continue
        key = str(cand)
        if key in seen_dest:
            continue
        seen_dest.add(key)
        dedup_dest.append(key)
    dest_candidates = dedup_dest

    origin_candidates: List[str] = [
        "origin",
        slots.get("origin"),
        slots.get("origin_city"),
        slots.get("origin_address"),
    ]
    _extend_geo_candidates("origin", origin_candidates)
    origin_geo = geo_cache.get("origin") if isinstance(geo_cache, dict) else {}
    if isinstance(origin_geo, dict):
        origin_candidates.extend([origin_geo.get("city"), origin_geo.get("district"), origin_geo.get("name")])
    dedup_origin: List[str] = []
    seen_origin: Set[str] = set()
    for cand in origin_candidates:
        if not cand:
            continue
        key = str(cand)
        if key in seen_origin:
            continue
        seen_origin.add(key)
        dedup_origin.append(key)
    origin_candidates = dedup_origin

    to_code = _resolve_station_code(normalized_lookup, dest_candidates)
    from_code = _resolve_station_code(normalized_lookup, origin_candidates)

    dest_key_set = {(_norm_city(cand) or cand) for cand in dest_candidates if isinstance(cand, str)}
    if not from_code:
        for key, code in normalized_lookup.items():
            norm_key = _norm_city(key) if isinstance(key, str) else key
            if code == to_code:
                continue
            if norm_key in dest_key_set:
                continue
            from_code = code
            break

    if not (from_code and to_code):
        return None

    last_success = tickets_state.get("last_success") if isinstance(tickets_state, dict) else None
    if isinstance(last_success, dict):
        if (
            last_success.get("date") == date
            and last_success.get("fromStation") == from_code
            and last_success.get("toStation") == to_code
        ):
            return None

    args = {"date": date, "fromStation": from_code, "toStation": to_code}
    existing_state = dict(tickets_state)

    tool_name = static_cfg.get("tool") or "12306__get-tickets"
    server, tool = _split_tool_name(tool_name)
    metadata_type = runtime_cfg.get("type") or static_cfg.get("result_type") or "tickets"
    metadata_source = runtime_cfg.get("source") or static_cfg.get("source") or "subgraph"

    logs: List[str] = ["--- 🚄 [子图] 车票信息 ---"]

    async def runner() -> DomainTaskResult:
        logs.append(f"  -> 查询: {from_code} -> {to_code} 于 {date}")
        try:
            raw = await ctx.mcp_manager.call_tool(server, tool, args)
            merged = await ctx.tool_runtime.post_process(
                tool_name,
                args,
                raw,
                session_ctx,
                {"type": metadata_type, "source": metadata_source},
            )
        except Exception as exc:
            logs.append(f"  -> 调用失败: {exc!r}")
            return DomainTaskResult(
                name=ctx.name,
                status="failed",
                tool=tool_name,
                args=args,
                payload={"success": False, "error": str(exc)},
                metadata={"type": metadata_type, "source": metadata_source, "subgraph": ctx.name},
                logs=logs,
                session_patch={
                    "tickets_state": {
                        **existing_state,
                        "last_failure": {
                            "date": date,
                            "fromStation": from_code,
                            "toStation": to_code,
                            "error": str(exc),
                        },
                    }
                },
            )

        success = bool(isinstance(merged, dict) and merged.get("success"))
        logs.append("  -> 状态: 成功" if success else "  -> 状态: 失败")
        payload = merged if isinstance(merged, dict) else {}

        updated_state = dict(existing_state)
        if success:
            updated_state["last_success"] = {"date": date, "fromStation": from_code, "toStation": to_code}
            updated_state.pop("last_failure", None)
        else:
            updated_state["last_failure"] = {
                "date": date,
                "fromStation": from_code,
                "toStation": to_code,
                "error": payload.get("error"),
                "error_type": payload.get("error_type"),
            }

        return DomainTaskResult(
            name=ctx.name,
            status="succeeded" if success else "failed",
            tool=tool_name,
            args=args,
            payload=payload,
            metadata={"type": metadata_type, "source": metadata_source, "subgraph": ctx.name},
            logs=logs,
            session_patch={"tickets_state": updated_state},
        )

    return runner()


def _resolve_station_code(lookup: Dict[str, str], candidates: List[Any]) -> Optional[str]:
    for cand in candidates or []:
        if not cand:
            continue
        key = str(cand)
        code = lookup.get(key)
        if code:
            return code
        norm_key = _norm_city(key)
        if norm_key and norm_key in lookup:
            return lookup[norm_key]
        for target, value in lookup.items():
            if not isinstance(target, str):
                continue
            if target and target in key:
                return value
            norm_target = _norm_city(target)
            if norm_target and norm_target in key:
                return value
    return None


# ---------------------------------------------------------------------------
# Ctrip Hotel task
# ---------------------------------------------------------------------------

def build_ctrip_hotel_task(ctx: TaskBuildContext) -> Optional[TaskCoroutine]:
    analysis = ctx.analysis or {}
    session_ctx = ctx.session_ctx or {}
    static_cfg = ctx.static_config or {}
    runtime_cfg = ctx.runtime_config or {}

    slots = analysis.get("slots", {}) if isinstance(analysis, dict) else {}
    features = analysis.get("features", []) if isinstance(analysis, dict) else []
    query = analysis.get("original_query", "") if isinstance(analysis, dict) else ""

    # 检查是否有酒店相关需求
    hotel_triggers = ["酒店", "住宿", "宾馆", "旅馆", "民宿", "hotel", "accommodation"]
    has_hotel_demand = (
        any(keyword in query.lower() for keyword in hotel_triggers) or
        any(isinstance(f, str) and any(keyword in f.lower() for keyword in hotel_triggers) for f in features) or
        any(key in slots and slots[key] is not None for key in ["hotel_target", "accommodation", "hotel_name", "hotel_city"])
    )

    # 跨城行程（起讫城市不同）且未否定住宿时也触发
    origin_city = _normalize_city(slots.get("origin_city")) if isinstance(slots, dict) else None
    destination_city = _normalize_city(slots.get("destination_city")) if isinstance(slots, dict) else None
    two_cities = bool(origin_city and destination_city and origin_city != destination_city)
    no_accommodation = bool(isinstance(slots, dict) and slots.get("no_accommodation"))

    if not (has_hotel_demand or (two_cities and not no_accommodation)):
        return None

    # 可选：在跨城但无显式酒店需求时，调用轻量澄清器进行判断
    if (two_cities and not has_hotel_demand and not no_accommodation):
        clarifier_cfg = (runtime_cfg.get("accommodation_clarifier") if isinstance(runtime_cfg, dict) else None) or \
                        (static_cfg.get("accommodation_clarifier") if isinstance(static_cfg, dict) else None) or {}
        enabled = bool(clarifier_cfg.get("enabled", False))
        threshold = float(clarifier_cfg.get("threshold", 0.35) or 0.35)
        # 仅在启用时尝试；失败/无返回即默认触发（不阻断主链路）
        if enabled:
            try:
                prob = await ctx.tool_runtime.clarify_accommodation(
                    query=query,
                    slots=slots,
                    session_context=session_ctx,
                    threshold=threshold,
                    enabled=True,
                    retries=int(clarifier_cfg.get("retries", 1) or 1),
                )
            except Exception:
                prob = None
            if prob is not None and prob < threshold:
                return None

    # 从地理缓存中获取位置信息
    geo_cache = session_ctx.get("geo_cache", {}) if isinstance(session_ctx, dict) else {}
    
    # 提取目标城市和位置
    target_city = None
    target_location = None
    
    # 从槽位中获取目标城市
    target_city = slots.get("hotel_city") or slots.get("destination_city") or slots.get("city")
    if target_city:
        target_city = _normalize_city(target_city)
    
    # 从地理缓存中获取位置信息
    if isinstance(geo_cache, dict):
        # 优先从destination获取
        dest_entry = geo_cache.get("destination")
        if isinstance(dest_entry, dict):
            target_location = dest_entry.get("location")
            if not target_city:
                target_city = _extract_city(dest_entry)
        
        # 如果没有destination，尝试从其他位置获取
        if not target_location:
            for key, value in geo_cache.items():
                if isinstance(value, dict) and value.get("location"):
                    target_location = value.get("location")
                    if not target_city:
                        target_city = _extract_city(value)
                    break

    # 构建查询参数
    args: Dict[str, Any] = {}
    
    # 城市参数
    if target_city:
        args["city"] = target_city
    
    # 位置参数
    if target_location:
        args["location"] = target_location
    
    # 日期参数
    checkin_date = slots.get("checkin_date") or slots.get("target_date") or slots.get("date")
    checkout_date = slots.get("checkout_date")
    if checkin_date:
        args["checkin_date"] = checkin_date
    if checkout_date:
        args["checkout_date"] = checkout_date
    
    # 酒店名称或关键词
    hotel_name = slots.get("hotel_name") or slots.get("hotel_target")
    if hotel_name:
        args["hotel_name"] = hotel_name
    
    # 价格范围
    price_range = slots.get("price_range")
    if price_range:
        args["price_range"] = price_range
    
    # 星级要求
    star_level = slots.get("star_level")
    if star_level:
        args["star_level"] = star_level

    # 如果没有必要参数，返回None
    if not args.get("city") and not args.get("location"):
        return None

    tool_name = static_cfg.get("tool") or "ctrip__hotel_search"
    server, tool = _split_tool_name(tool_name)
    metadata_type = runtime_cfg.get("type") or static_cfg.get("result_type") or "ctrip_hotel"
    metadata_source = runtime_cfg.get("source") or static_cfg.get("source") or "subgraph"

    async def runner() -> DomainTaskResult:
        logs: List[str] = ["--- 🏨 [子图] 携程酒店搜索 ---"]
        try:
            arg_preview = ctx.plan_manager._format_args(args)  # type: ignore[attr-defined]
            logs.append(f"  -> 调用: {tool_name} {arg_preview}")
            
            raw = await ctx.mcp_manager.call_tool(server, tool, args)
            merged = await ctx.tool_runtime.post_process(
                tool_name,
                args,
                raw,
                session_ctx,
                {"type": metadata_type, "source": metadata_source},
            )
        except Exception as exc:
            logs.append(f"  -> 调用失败: {exc!r}")
            return DomainTaskResult(
                name=ctx.name,
                status="failed",
                tool=tool_name,
                args=args,
                payload={"success": False, "error": str(exc)},
                metadata={"type": metadata_type, "source": metadata_source, "subgraph": ctx.name},
                logs=logs,
            )

        success = bool(isinstance(merged, dict) and merged.get("success"))
        logs.append("  -> 状态: 成功" if success else "  -> 状态: 失败")
        payload = merged if isinstance(merged, dict) else {}
        
        return DomainTaskResult(
            name=ctx.name,
            status="succeeded" if success else "failed",
            tool=tool_name,
            args=args,
            payload=payload,
            metadata={"type": metadata_type, "source": metadata_source, "subgraph": ctx.name},
            logs=logs,
        )

    return runner()
