from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple

# 通用“到达站选择”助手：不调用外部工具，仅基于已有上下文挑选最优站点
# 规则（无硬编码城市）：
# - 从 session_ctx.station_codes 中收集候选 (name->code)，跳过特殊键(origin/destination/_city_cache)
# - 若存在 _city_cache（来自城市接口），也纳入其中（取 station_name/code）
# - 目标城市：analysis.slots.destination_city 或 analysis.slots.city；若缺失，尝试 geo_cache.destination.city
# - 打分：
#   · 名称包含目标城市 -> +2
#   · 名称包含“东/南/西/北”不做偏置（避免方向偏置硬编码），仅保留中立
#   · 其它 -> +0
# - 返回分数最高者；并附带 candidates 供参考

def _extract_target_city(analysis: Dict[str, Any], session_ctx: Dict[str, Any]) -> Optional[str]:
    city = None
    try:
        sl = analysis.get("slots", {}) if isinstance(analysis, dict) else {}
        city = sl.get("destination_city") or sl.get("city")
        if not city:
            geo = session_ctx.get("geo_cache", {}) if isinstance(session_ctx, dict) else {}
            dest = geo.get("destination")
            if isinstance(dest, dict):
                city = dest.get("city")
    except Exception:
        return city
    return city


def _collect_candidates(session_ctx: Dict[str, Any]) -> List[Tuple[str, str]]:
    result: List[Tuple[str, str]] = []
    sc = session_ctx.get("station_codes", {}) if isinstance(session_ctx, dict) else {}
    if isinstance(sc, dict):
        for k, v in sc.items():
            if k in ("origin", "destination", "_city_cache"):
                continue
            if isinstance(k, str) and isinstance(v, str) and v and len(v) >= 2:
                result.append((k, v))
        # 来自城市缓存的候选
        cache = sc.get("_city_cache")
        if isinstance(cache, dict):
            for _, arr in cache.items():
                if isinstance(arr, list):
                    for item in arr:
                        if isinstance(item, dict):
                            name = item.get("station_name") or item.get("name")
                            code = item.get("station_code") or item.get("code")
                            if isinstance(name, str) and isinstance(code, str):
                                result.append((name, code))
    # 去重
    seen = set()
    uniq: List[Tuple[str, str]] = []
    for name, code in result:
        key = f"{name}|{code}"
        if key in seen:
            continue
        seen.add(key)
        uniq.append((name, code))
    return uniq


def _score(name: str, target_city: Optional[str]) -> float:
    score = 0.0
    if isinstance(target_city, str) and target_city and target_city in name:
        score += 2.0
    return score


def select_best_station(session_ctx: Dict[str, Any], analysis: Dict[str, Any]) -> Dict[str, Any]:
    try:
        target_city = _extract_target_city(analysis, session_ctx)
        cands = _collect_candidates(session_ctx)
        if not cands:
            return {}
        scored = sorted(((name, code, _score(name, target_city)) for name, code in cands), key=lambda x: (-x[2], x[0]))
        if not scored:
            return {}
        best = scored[0]
        return {
            "best": {"name": best[0], "code": best[1], "score": best[2]},
            "candidates": [{"name": n, "code": c, "score": s} for n, c, s in scored[:8]],
        }
    except Exception:
        return {}
