"""Print the headline rows from bench/results.json."""

from __future__ import annotations

import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results.json"


def _pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.1f}%"


def main() -> int:
    report = json.loads(RESULTS.read_text(encoding="utf-8"))
    for column in ("base", "presidio"):
        block = report.get(column)
        print(f"== {column} ==")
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
        halves = block.get("halves")
        printed = [("all", block)]
        if isinstance(halves, dict):
            printed.extend((name, halves[name]) for name in ("dev", "heldout") if name in halves)
        for half_name, half in printed:
            print(f"-- {half_name} n={half['n']} --")
            for row in half["rows"]:
                print(
                    f"{row['corpus']}\t{row['arrival']}\t{row['label']}\t"
                    f"n={row['n']}\tcatch={_pct(row['catch_rate'])}\t"
                    f"flag={_pct(row['flag_rate'])}\tfa={_pct(row['false_alarm_rate'])}\t"
                    f"pii_only={_pct(row.get('pii_only_rate'))}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
