#!/usr/bin/env python3
"""LangGraph telemetry summariser.

Reads ``logs/telemetry.json`` and produces aggregated metrics that highlight
tool reliability, latency, and Plan Critic concurrency adjustments.  Results
can be emitted as plain text or JSON for downstream automation.
"""

from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence


DEFAULT_TELEMETRY_PATH = Path("logs/telemetry.json")


@dataclass
class ToolStat:
    name: str
    success: int
    failure: int
    avg_latency: Optional[float]

    @property
    def total(self) -> int:
        return self.success + self.failure

    @property
    def success_rate(self) -> float:
        return self.success / self.total if self.total else 0.0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Summarise LangGraph telemetry metrics")
    parser.add_argument(
        "--telemetry",
        type=Path,
        default=DEFAULT_TELEMETRY_PATH,
        help="路径：telemetry.json（默认 logs/telemetry.json）",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=8,
        help="展示前 N 个工具的指标（默认 8）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="若指定，则将输出写入该文件，而不是打印到终端",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 格式输出汇总结果",
    )
    return parser.parse_args()


def load_telemetry(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"tool_usage": {}, "runs": [], "plan_trace": [], "plan_critic": []}
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle) or {}
    if not isinstance(payload, dict):
        return {"tool_usage": {}, "runs": [], "plan_trace": [], "plan_critic": []}
    payload.setdefault("tool_usage", {})
    payload.setdefault("runs", [])
    payload.setdefault("plan_trace", [])
    payload.setdefault("plan_critic", [])
    return payload


def aggregate_tool_usage(usage: Dict[str, Dict[str, Any]]) -> List[ToolStat]:
    stats: List[ToolStat] = []
    for name, raw in usage.items():
        success = int(raw.get("success", 0) or 0)
        failure = int(raw.get("failure", 0) or 0)
        latencies = raw.get("latencies", []) or []
        avg_latency = statistics.mean(latencies) if latencies else None
        stats.append(ToolStat(name=name, success=success, failure=failure, avg_latency=avg_latency))
    stats.sort(key=lambda item: (item.total, item.success_rate), reverse=True)
    return stats


def summarize_plan_critic(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    if not records:
        return {
            "total_records": 0,
            "last_parallel": None,
            "adjustments": [],
        }

    adjustments: List[Dict[str, Any]] = []
    last_parallel: Optional[int] = None
    for entry in records:
        detail = entry.get("detail") or {}
        notes = detail.get("notes")
        promoted = detail.get("promoted")
        deferred = detail.get("deferred")
        max_info = detail.get("max_parallel")
        current_parallel: Optional[int] = None
        previous = None
        if isinstance(max_info, dict):
            current_parallel = max_info.get("current")
            previous = max_info.get("previous")
        elif isinstance(max_info, int):
            current_parallel = max_info
        if isinstance(current_parallel, int):
            last_parallel = current_parallel
        adjustments.append(
            {
                "timestamp": entry.get("timestamp"),
                "concurrency": {
                    "previous": previous,
                    "current": current_parallel,
                },
                "promoted": promoted,
                "deferred": deferred,
                "notes": notes,
            }
        )

    return {
        "total_records": len(records),
        "last_parallel": last_parallel,
        "adjustments": [adj for adj in adjustments if any(adj.values())],
    }


def summarize_runs(runs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    planned_lengths: List[int] = []
    for run in runs:
        planned = run.get("planned_tools")
        if isinstance(planned, Iterable):
            planned_lengths.append(len(list(planned)))
    if planned_lengths:
        avg_tools = statistics.mean(planned_lengths)
        median_tools = statistics.median(planned_lengths)
        max_tools = max(planned_lengths)
    else:
        avg_tools = median_tools = max_tools = 0
    return {
        "total_runs": len(runs),
        "avg_tools_per_plan": round(avg_tools, 2) if avg_tools else 0,
        "median_tools_per_plan": median_tools,
        "max_tools_per_plan": max_tools,
    }


def build_report(telemetry: Dict[str, Any], top: int) -> Dict[str, Any]:
    tool_stats = aggregate_tool_usage(telemetry.get("tool_usage", {}))
    top_tools = tool_stats[: max(1, top)]
    failing = [stat for stat in tool_stats if stat.failure]
    plan_critic = summarize_plan_critic(telemetry.get("plan_critic", []))
    runs_summary = summarize_runs(telemetry.get("runs", []))

    return {
        "top_tools": [
            {
                "name": stat.name,
                "calls": stat.total,
                "success": stat.success,
                "failure": stat.failure,
                "success_rate": round(stat.success_rate, 3),
                "avg_latency": round(stat.avg_latency, 3) if stat.avg_latency is not None else None,
            }
            for stat in top_tools
        ],
        "tools_with_failures": [
            {
                "name": stat.name,
                "failure": stat.failure,
                "calls": stat.total,
            }
            for stat in failing
        ],
        "plan_critic": plan_critic,
        "runs": runs_summary,
        "raw_counts": {
            "tools_tracked": len(tool_stats),
            "telemetry_runs": runs_summary["total_runs"],
        },
    }


def render_text_report(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("=== LangGraph Telemetry Summary ===")
    lines.append("")
    lines.append("Top Tools:")
    if report["top_tools"]:
        for idx, entry in enumerate(report["top_tools"], start=1):
            rate = f"{entry['success_rate'] * 100:.1f}%"
            latency = entry["avg_latency"]
            latency_txt = f"{latency:.3f}s" if isinstance(latency, (int, float)) else "-"
            lines.append(
                f"  {idx}. {entry['name']} | calls={entry['calls']} | success={rate} | avg_latency={latency_txt}"
            )
    else:
        lines.append("  (no tool usage recorded)")

    if report["tools_with_failures"]:
        lines.append("")
        lines.append("Tools With Failures:")
        for entry in report["tools_with_failures"]:
            lines.append(
                f"  - {entry['name']} | failure={entry['failure']} / {entry['calls']}"
            )

    lines.append("")
    critic = report["plan_critic"]
    lines.append("Plan Critic Insights:")
    lines.append(
        f"  Records={critic['total_records']} | last_parallel={critic['last_parallel']}"
    )
    for adj in critic.get("adjustments", [])[-3:]:
        concurrency = adj.get("concurrency") or {}
        prev = concurrency.get("previous")
        curr = concurrency.get("current")
        lines.append(
            f"    · {adj.get('timestamp')}: parallel {prev} → {curr}; promoted={adj.get('promoted')}; deferred={adj.get('deferred')}"
        )

    lines.append("")
    runs = report["runs"]
    lines.append(
        "Recent Runs: total={total_runs}, avg_tools={avg_tools_per_plan}, median={median_tools_per_plan}, max={max_tools_per_plan}".format(
            **runs
        )
    )

    lines.append("")
    lines.append(
        f"Tracked Tools: {report['raw_counts']['tools_tracked']} | Recorded Runs: {report['raw_counts']['telemetry_runs']}"
    )
    return "\n".join(lines)


def write_output(content: str, output_path: Optional[Path]) -> None:
    if output_path is None:
        print(content)
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")


def main() -> None:
    args = parse_args()
    telemetry = load_telemetry(args.telemetry)
    report = build_report(telemetry, args.top)
    if args.json:
        content = json.dumps(report, ensure_ascii=False, indent=2)
    else:
        content = render_text_report(report)
    write_output(content, args.output)


if __name__ == "__main__":
    main()
