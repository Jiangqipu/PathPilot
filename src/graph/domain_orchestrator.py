from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Sequence, Tuple, Set

from src.plan_manager import PlanManager
from src.tool_runtime_coordinator import ToolRuntimeCoordinator
from src.multi_mcp_manager import MultiMCPManager


class DomainTaskResult:
    __slots__ = ("name", "status", "tool", "args", "payload", "metadata", "logs", "session_patch")

    def __init__(
        self,
        name: str,
        status: str,
        tool: Optional[str],
        args: Optional[Dict[str, Any]],
        payload: Optional[Dict[str, Any]],
        metadata: Optional[Dict[str, Any]],
        logs: Optional[Sequence[str]] = None,
        session_patch: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.name = name
        self.status = status
        self.tool = tool
        self.args = args or {}
        self.payload = payload or {}
        self.metadata = metadata or {}
        self.logs = list(logs or [])
        self.session_patch = session_patch or {}


class ParallelDomainOrchestrator:
    """并行执行跨领域子任务的调度器。"""

    STATUS_SUCCEEDED = "succeeded"
    STATUS_FAILED = "failed"
    STATUS_SKIPPED = "skipped"

    def __init__(
        self,
        mcp_manager: MultiMCPManager,
        tool_runtime: ToolRuntimeCoordinator,
        plan_manager: PlanManager,
    ) -> None:
        self._mcp_manager = mcp_manager
        self._tool_runtime = tool_runtime
        self._plan_manager = plan_manager

    async def run(
        self,
        analysis: Dict[str, Any],
        plan: List[Dict[str, Any]],
        session_ctx: Dict[str, Any],
        cfg: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, Any], List[str]]:
        """执行符合条件的领域任务，返回更新后的 plan、session 和输出。"""

        updated_plan = list(plan or [])
        merged_session = dict(session_ctx or {})
        outputs: Dict[str, Any] = {}
        logs: List[str] = []

        tasks: List[asyncio.Task[Optional[DomainTaskResult]]] = []

        transit_enabled = bool((cfg.get("transit") or {}).get("enabled", True))
        tickets_enabled = bool((cfg.get("tickets") or {}).get("enabled", True))

        if transit_enabled:
            maybe_task = self._build_transit_task(analysis, merged_session)
            if maybe_task is not None:
                tasks.append(asyncio.create_task(maybe_task))

        if tickets_enabled:
            maybe_task = self._build_tickets_task(analysis, merged_session)
            if maybe_task is not None:
                tasks.append(asyncio.create_task(maybe_task))

        if not tasks:
            return updated_plan, merged_session, outputs, logs

        results = await asyncio.gather(*tasks, return_exceptions=True)

        for res in results:
            if isinstance(res, Exception):
                logs.append(f"  -> 子图执行异常: {res!r}")
                continue
            if res is None:
                continue
            logs.extend(res.logs)
            if res.session_patch:
                merged_session.update(res.session_patch)
            if res.payload:
                outputs[res.name] = res.payload
            if res.tool:
                self._integrate_tool_result(updated_plan, res)

        return updated_plan, merged_session, outputs, logs

    # ------------------------------------------------------------------
    # Transit
    # ------------------------------------------------------------------
    def _build_transit_task(
        self,
        analysis: Dict[str, Any],
        session_ctx: Dict[str, Any],
    ) -> Optional[asyncio.Future]:
        features = (analysis or {}).get("features") or []
        category = (analysis or {}).get("category")
        try:
            signal = any(
                isinstance(f, str) and ("公交" in f or "地铁" in f or "公共交通" in f)
                for f in features
            ) or category in {"route", "travel_itinerary", "transit"}
        except Exception:
            signal = False
        geo_cache = (session_ctx or {}).get("geo_cache", {}) if isinstance(session_ctx, dict) else {}
        origin_loc = (geo_cache.get("origin") or {}).get("location") if isinstance(geo_cache, dict) else None
        dest_loc = (geo_cache.get("destination") or {}).get("location") if isinstance(geo_cache, dict) else None
        if not (signal and origin_loc and dest_loc):
            return None

        slots = (analysis or {}).get("slots", {}) if isinstance(analysis, dict) else {}
        args: Dict[str, Any] = {
            "origin": origin_loc,
            "destination": dest_loc,
        }
        origin_city = slots.get("origin_city") or slots.get("city")
        dest_city = slots.get("destination_city")
        if origin_city:
            args["city"] = self._normalize_city(origin_city)
        if dest_city:
            args["cityd"] = self._normalize_city(dest_city)

        async def task() -> DomainTaskResult:
            tool_name = "amap__maps_direction_transit_integrated"
            logs: List[str] = ["--- 🚦 [子图] 公交路径 ---"]
            try:
                raw = await self._mcp_manager.call_tool("amap", "maps_direction_transit_integrated", args)
                merged = await self._tool_runtime.post_process(
                    tool_name,
                    args,
                    raw,
                    session_ctx,
                    {"type": "transit", "source": "subgraph"},
                )
            except Exception as exc:
                logs.append(f"  -> 调用失败: {exc!r}")
                return DomainTaskResult(
                    name="transit",
                    status=self.STATUS_FAILED,
                    tool=tool_name,
                    args=args,
                    payload={"success": False, "error": str(exc)},
                    metadata={"type": "transit", "source": "subgraph"},
                    logs=logs,
                )

            success = bool(isinstance(merged, dict) and merged.get("success"))
            if success:
                logs.append("  -> 状态: 成功")
            else:
                logs.append("  -> 状态: 失败")
            return DomainTaskResult(
                name="transit",
                status=self.STATUS_SUCCEEDED if success else self.STATUS_FAILED,
                tool=tool_name,
                args=args,
                payload=merged if isinstance(merged, dict) else {},
                metadata={"type": "transit", "source": "subgraph"},
                logs=logs,
            )

        return task()

    # ------------------------------------------------------------------
    # Tickets
    # ------------------------------------------------------------------
    def _build_tickets_task(
        self,
        analysis: Dict[str, Any],
        session_ctx: Dict[str, Any],
    ) -> Optional[asyncio.Future]:
        station_map_raw = (session_ctx or {}).get('station_codes', {}) if isinstance(session_ctx, dict) else {}
        tickets_state = (session_ctx or {}).get('tickets_state', {}) if isinstance(session_ctx, dict) else {}
        if not isinstance(tickets_state, dict):
            tickets_state = {}
        slots = (analysis or {}).get('slots', {}) if isinstance(analysis, dict) else {}
        date = slots.get('target_date') or slots.get('date')
        geo_cache = (session_ctx or {}).get('geo_cache', {}) if isinstance(session_ctx, dict) else {}

        if not isinstance(station_map_raw, dict):
            station_map_raw = {}
        normalized_lookup: Dict[str, str] = {}
        for key, value in station_map_raw.items():
            if not isinstance(key, str) or not value:
                continue
            normalized_lookup.setdefault(key, value)
            norm_key = self._normalize_city(key)
            if norm_key and norm_key not in normalized_lookup:
                normalized_lookup[norm_key] = value

        if not date:
            return None

        def _extend_geo_candidates(slot_label: str, candidates: List[str]) -> None:
            if not isinstance(geo_cache, dict):
                return
            slot_value = slots.get(slot_label)
            slot_addr = slots.get(f'{slot_label}_address')
            possible_keys: List[str] = []
            for candidate in (slot_label, slot_value, slot_addr):
                if isinstance(candidate, str) and candidate and candidate not in possible_keys:
                    possible_keys.append(candidate)
            for key in possible_keys:
                if not key:
                    continue
                entry = geo_cache.get(key)
                if isinstance(entry, dict):
                    for field in ('city', 'cityname', 'pname', 'adname', 'district', 'name', 'address'):
                        value = entry.get(field)
                        if isinstance(value, str):
                            candidates.append(value)
            if isinstance(slot_value, str):
                for entry in geo_cache.values():
                    if not isinstance(entry, dict):
                        continue
                    match_name = entry.get('name') or ""
                    match_addr = entry.get('address') or ""
                    if (
                        (isinstance(match_name, str) and (slot_value in match_name or match_name in slot_value))
                        or (isinstance(match_addr, str) and (slot_value in match_addr or match_addr in slot_value))
                    ):
                        for field in ('city', 'cityname', 'pname', 'adname', 'district', 'name', 'address'):
                            value = entry.get(field)
                            if isinstance(value, str):
                                candidates.append(value)

        dest_candidates: List[str] = [
            'destination',
            slots.get('destination'),
            slots.get('destination_city'),
            slots.get('destination_address'),
            slots.get('hotel_target'),
        ]
        _extend_geo_candidates('destination', dest_candidates)
        dest_geo = geo_cache.get('destination') if isinstance(geo_cache, dict) else {}
        if isinstance(dest_geo, dict):
            dest_candidates.extend([dest_geo.get('city'), dest_geo.get('district'), dest_geo.get('name')])
        # Remove falsy and deduplicate while preserving order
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
            'origin',
            slots.get('origin'),
            slots.get('origin_city'),
            slots.get('origin_address'),
        ]
        _extend_geo_candidates('origin', origin_candidates)
        origin_geo = geo_cache.get('origin') if isinstance(geo_cache, dict) else {}
        if isinstance(origin_geo, dict):
            origin_candidates.extend([origin_geo.get('city'), origin_geo.get('district'), origin_geo.get('name')])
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

        to_code = self._resolve_station_code(normalized_lookup, dest_candidates)
        from_code = self._resolve_station_code(normalized_lookup, origin_candidates)

        dest_key_set = {self._norm_city(cand) for cand in dest_candidates if isinstance(cand, str)}
        if not from_code:
            for key, code in normalized_lookup.items():
                norm_key = self._norm_city(key) if isinstance(key, str) else key
                if code == to_code:
                    continue
                if norm_key in dest_key_set:
                    continue
                from_code = code
                break

        if not normalized_lookup:
            return None

        if not (from_code and to_code):
            return None

        last_success = tickets_state.get('last_success') if isinstance(tickets_state, dict) else None
        if isinstance(last_success, dict):
            if (
                last_success.get('date') == date
                and last_success.get('fromStation') == from_code
                and last_success.get('toStation') == to_code
            ):
                return None

        logs: List[str] = ["--- 🚄 [子图] 车票信息 ---"]

        args = {"date": date, "fromStation": from_code, "toStation": to_code}
        existing_state = dict(tickets_state)

        async def task() -> DomainTaskResult:
            tool_name = "12306__get-tickets"
            logs.append(f"  -> 查询: {from_code} -> {to_code} 于 {date}")
            try:
                raw = await self._mcp_manager.call_tool("12306", "get-tickets", args)
                merged = await self._tool_runtime.post_process(
                    tool_name,
                    args,
                    raw,
                    session_ctx,
                    {"type": "tickets", "source": "subgraph"},
                )
            except Exception as exc:
                logs.append(f"  -> 调用失败: {exc!r}")
                return DomainTaskResult(
                    name="tickets",
                    status=self.STATUS_FAILED,
                    tool=tool_name,
                    args=args,
                    payload={"success": False, "error": str(exc)},
                    metadata={"type": "tickets", "source": "subgraph"},
                    logs=logs,
                    session_patch={"tickets_state": {**existing_state, "last_failure": {"date": date, "fromStation": from_code, "toStation": to_code, "error": str(exc)}}},
                )

            success = bool(isinstance(merged, dict) and merged.get("success"))
            logs.append("  -> 状态: 成功" if success else "  -> 状态: 失败")
            updated_state = dict(existing_state)
            if success:
                updated_state["last_success"] = {"date": date, "fromStation": from_code, "toStation": to_code}
                updated_state.pop("last_failure", None)
            else:
                updated_state["last_failure"] = {
                    "date": date,
                    "fromStation": from_code,
                    "toStation": to_code,
                    "error": merged.get("error"),
                    "error_type": merged.get("error_type"),
                }
            return DomainTaskResult(
                name="tickets",
                status=self.STATUS_SUCCEEDED if success else self.STATUS_FAILED,
                tool=tool_name,
                args=args,
                payload=merged if isinstance(merged, dict) else {},
                metadata={"type": "tickets", "source": "subgraph"},
                logs=logs,
                session_patch={"tickets_state": updated_state},
            )

        return task()


    # ------------------------------------------------------------------
    # Helpers
    def _norm_city(self, val: Optional[str]) -> Optional[str]:
        if not val:
            return None
        txt = str(val).strip()
        if txt.endswith('市') and len(txt) > 1:
            return txt[:-1]
        return txt or None

    def _resolve_station_code(self, lookup: Dict[str, str], candidates: List[Any]) -> Optional[str]:
        for cand in candidates or []:
            if not cand:
                continue
            key = str(cand)
            code = lookup.get(key)
            if code:
                return code
            norm_key = self._norm_city(key)
            if norm_key and norm_key in lookup:
                return lookup[norm_key]
            for target, value in lookup.items():
                if not isinstance(target, str):
                    continue
                if target and target in key:
                    return value
                norm_target = self._norm_city(target)
                if norm_target and norm_target in key:
                    return value
        return None

    # ------------------------------------------------------------------
    def _integrate_tool_result(self, plan: List[Dict[str, Any]], result: DomainTaskResult) -> None:
        if result.status == self.STATUS_SKIPPED:
            return
        tool_name = result.tool
        if not tool_name:
            return
        plan_item = None
        for item in plan:
            if not isinstance(item, dict):
                continue
            if item.get("tool") != tool_name:
                continue
            if self._args_subset(item.get("args", {}), result.args):
                plan_item = item
                break
        if plan_item is None:
            plan_item = {
                "tool": tool_name,
                "args": dict(result.args),
                "priority": result.metadata.get("priority", 0.0),
                "status": PlanManager.STATUS_PENDING,
                "metadata": dict(result.metadata),
            }
            plan.append(plan_item)

        payload = result.payload if isinstance(result.payload, dict) else {}
        success = payload.get("success")
        if result.status == self.STATUS_SUCCEEDED or success is True:
            plan_item["status"] = PlanManager.STATUS_SUCCEEDED
            plan_item.pop("last_error", None)
            plan_item.pop("last_error_type", None)
            plan_item["last_result_excerpt"] = self._plan_summary(payload)
        elif result.status == self.STATUS_FAILED or success is False:
            plan_item["status"] = PlanManager.STATUS_FAILED
            plan_item["last_error"] = payload.get("error") or payload.get("message")
            plan_item["last_error_type"] = payload.get("error_type")
            plan_item["last_result_excerpt"] = self._plan_summary(payload)
        else:
            plan_item.setdefault("last_result_excerpt", self._plan_summary(payload))

    def _plan_summary(self, payload: Dict[str, Any]) -> str:
        return self._plan_manager._summarize(payload.get("result") if isinstance(payload, dict) else None)

    def _normalize_city(self, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        txt = str(value).strip()
        if txt.endswith("市") and len(txt) > 1:
            return txt[:-1]
        return txt or None

    def _args_subset(self, expected: Dict[str, Any], actual: Dict[str, Any]) -> bool:
        if not isinstance(expected, dict) or not isinstance(actual, dict):
            return False
        for key, value in expected.items():
            if key not in actual:
                return False
            other = actual[key]
            if isinstance(value, dict):
                if not self._args_subset(value, other):
                    return False
            else:
                if other != value:
                    return False
        return True
