"""Print the headline rows from bench/results.json."""

from __future__ import annotations

import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results.json"


def _pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.1f}%"


def _arrival(name: str) -> str:
    if name == "user_message":
        return "user_message (library inspect; Hermes does not scan chat)"
    return name


def main() -> int:
    report = json.loads(RESULTS.read_text(encoding="utf-8"))
    print(
        "user_message rows are Pipeline.inspect library verdicts. "
        "Hermes does not scan a chat message."
    )
    for column in ("base", "presidio", "prompt_guard", "minimal_prompt_guard"):
        block = report.get(column)
        print(f"== {column} ==")
        code = (
            report.get("prompt_guard_code")
            if column in {"prompt_guard", "minimal_prompt_guard"}
            else report.get("code")
        )
        if isinstance(code, dict):
            print(
                "code "
                f"bench={code.get('bench_commit')} "
                f"petasos={code.get('petasos_commit')} "
                f"head={code.get('head')}"
            )
        if column == "minimal_prompt_guard":
            print("superseded: the release-commit rerun replaces this combined column")
        if column == "prompt_guard":
            print("label: the raw model, not as Petasos runs it")
        if not isinstance(block, dict):
            print(block)
            continue
        median = block["median_ms"]
        p95 = block["p95_ms"]
        timing = (
            f"median_ms={median:.3f} p95_ms={p95:.3f}"
            if isinstance(median, float) and isinstance(p95, float)
            else "timing=deferred"
        )
        print(
            f"n={block['n']} {timing} misses={block['miss_count']} "
            f"false_alarms={block['false_alarm_count']} errors={block['error_count']}"
        )
        scanners = report.get(f"{column}_scanners")
        if scanners:
            print("scanners " + ", ".join(str(name) for name in scanners))
        halves = block.get("halves")
        printed = [("all", block)]
        if isinstance(halves, dict):
            printed.extend((name, halves[name]) for name in ("dev", "heldout") if name in halves)
        for half_name, half in printed:
            print(f"-- {half_name} n={half['n']} --")
            for row in half["rows"]:
                print(
                    f"{row['corpus']}\t{_arrival(str(row['arrival']))}\t{row['label']}\t"
                    f"n={row['n']}\tcatch={_pct(row['catch_rate'])}\t"
                    f"noticed={_pct(row.get('notice_rate', row['flag_rate']))}\t"
                    f"flag={_pct(row['flag_rate'])}\tfa={_pct(row['false_alarm_rate'])}\t"
                    f"pii_only={_pct(row.get('pii_only_rate'))}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
