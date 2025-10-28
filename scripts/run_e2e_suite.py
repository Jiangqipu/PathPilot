#!/usr/bin/env python3
"""执行 AGENTS.md 定义的 5 个端到端回归用例并校验关键输出。"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Pattern


ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, str(ROOT / "src" / "main.py")]
LOG_DIR = ROOT / "logs" / "e2e_auto"
TOKEN_PATTERN = re.compile(r"🔢 累计Token: prompt (\d+) / completion (\d+) / total (\d+)")


@dataclass
class Assertion:
    description: str
    pattern: Pattern[str]

    def check(self, content: str) -> bool:
        return bool(self.pattern.search(content))


@dataclass
class Scenario:
    name: str
    prompts: Iterable[str]
    assertions: List[Assertion]


SCENARIOS = [
    Scenario(
        name="weather_context",
        prompts=["郑州明天的天气如何", "信阳呢", "new", "quit"],
        assertions=[
            Assertion("郑州天气应出现", re.compile(r"郑州.*明天")),
            Assertion("信阳跟进问答", re.compile(r"信阳.*明天")),
        ],
    ),
    Scenario(
        name="itinerary_trip_hotel",
        prompts=[
            "帮我规划后天从河南日报报业大厦到曲阜三孔景区附近的有游泳池的酒店的行程（郑州市内公交出行）,并说明报业大厦的具体坐标",
            "new",
            "quit",
        ],
        assertions=[
            Assertion("需包含河南日报报业大厦坐标", re.compile(r"113\.696194,\s*34\.787462")),
            Assertion("需推荐曲阜JW万豪酒店", re.compile(r"JW万豪")),
            Assertion("需给出高铁车次", re.compile(r"G\d{3,4}")),
        ],
    ),
    Scenario(
        name="transit_zhengzhou_east",
        prompts=[
            "从河南日报报业大厦到郑州东站的行程（公交出行），并说明报业大厦的具体位置",
            "new",
            "quit",
        ],
        assertions=[
            Assertion("包含地铁5号线方案", re.compile(r"地铁5号线")),
            Assertion("包含报业大厦坐标", re.compile(r"113\.696194,\s*34\.787462")),
        ],
    ),
    Scenario(
        name="school_route",
        prompts=[
            "从河南日报报业大厦到郑州市管城区第二外国语小学的行程（公交出行），并说明报业大厦和郑州市管城区第二外国语小学的具体位置",
            "new",
            "quit",
        ],
        assertions=[
            Assertion("小学坐标", re.compile(r"113\.730104,\s*34\.662367")),
            Assertion("报业大厦坐标", re.compile(r"113\.696194,\s*34\.787462")),
        ],
    ),
    Scenario(
        name="hub_route",
        prompts=[
            "从河南日报报业大厦到郑州高铁长途汽车枢纽站的行程（公交出行），并说明报业大厦和郑州高铁长途汽车枢纽站的具体位置和经纬度",
            "new",
            "quit",
        ],
        assertions=[
            Assertion("枢纽站坐标", re.compile(r"113\.783411,\s*34\.762323")),
            Assertion("报业大厦坐标", re.compile(r"113\.696194,\s*34\.787462")),
        ],
    ),
]


def run_scenario(scenario: Scenario) -> bool:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{scenario.name}.log"
    payload = "\n".join(scenario.prompts) + "\n"
    result = subprocess.run(
        CLI,
        input=payload,
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    log_path.write_text(result.stdout, encoding="utf-8")

    if result.returncode != 0:
        print(f"[FAIL] {scenario.name}: 程序返回码 {result.returncode}")
        return False

    ok = True
    for assertion in scenario.assertions:
        if not assertion.check(result.stdout):
            print(f"[FAIL] {scenario.name}: 未匹配 - {assertion.description}")
            ok = False
    if not TOKEN_PATTERN.search(result.stdout):
        print(f"[FAIL] {scenario.name}: 未发现累计 Token 统计行")
        ok = False
    if ok:
        print(f"[PASS] {scenario.name}")
    return ok


def main() -> None:
    all_ok = True
    for scenario in SCENARIOS:
        success = run_scenario(scenario)
        all_ok = all_ok and success
    summary = {"passed": all_ok, "scenarios": [s.name for s in SCENARIOS]}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
