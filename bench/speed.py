"""Time MinimalScanner on the ordinary benchmark texts.

The release speed gate compares the published 0.5.0 wheel with the release
commit. Each side scans the same ordinary texts. The figure is milliseconds
per 1,000,000 characters. Runs alternate inside one session.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from bench.env import drop_hermes_variables
from bench.fetch import fetch_all
from bench.items import load_all
from bench.speed_measure import measure

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ROOT / ".bench-cache" / "speed-ordinary.json"
MEASURE = Path(__file__).resolve().parent / "speed_measure.py"


def ordinary_texts(limit: int | None = None) -> list[dict[str, str]]:
    """Return ordinary benchmark texts. The caller must not print them."""
    fetch_all()
    rows = [
        {"item_id": item.item_id, "text": item.text}
        for item in load_all()
        if item.label == "benign"
    ]
    if limit is not None:
        rows = rows[:limit]
    return rows


def write_texts(limit: int | None = None) -> Path:
    rows = ordinary_texts(limit)
    TEXTS.parent.mkdir(parents=True, exist_ok=True)
    TEXTS.write_text(json.dumps(rows) + "\n", encoding="utf-8")
    return TEXTS


def _run_measure(python: str, texts: Path, *, checkout: Path | None) -> dict[str, Any]:
    env = os.environ.copy()
    if checkout is None:
        env.pop("PYTHONPATH", None)
    else:
        env["PYTHONPATH"] = str(checkout)
    completed = subprocess.run(
        [python, str(MEASURE), str(texts)],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(texts.parent),
        env=env,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "measure failed"
        raise ValueError(detail)
    loaded = json.loads(completed.stdout)
    if not isinstance(loaded, dict):
        raise ValueError("measure output is not an object")
    return loaded


def compare(
    baseline: str, candidate: str, rounds: int, texts: Path, candidate_checkout: Path
) -> dict[str, Any]:
    """Alternate the two interpreters. Odd rounds reverse the order."""
    if rounds < 1:
        raise ValueError("rounds must be positive")
    rows: list[dict[str, Any]] = []
    for round_index in range(rounds):
        order = ("baseline", "candidate") if round_index % 2 == 0 else ("candidate", "baseline")
        measured: dict[str, dict[str, Any]] = {}
        for name in order:
            python = baseline if name == "baseline" else candidate
            checkout = None if name == "baseline" else candidate_checkout
            measured[name] = _run_measure(python, texts, checkout=checkout)
        rows.append({"round": round_index + 1, "order": list(order), **measured})
    return {
        "rounds": rounds,
        "ordinary_items": rows[0]["baseline"]["items"],
        "characters": rows[0]["baseline"]["characters"],
        "baseline_python": baseline,
        "candidate_python": candidate,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure", type=Path, default=None)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--baseline", default=None)
    parser.add_argument("--candidate", default=None)
    parser.add_argument("--candidate-checkout", type=Path, default=ROOT)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)
    drop_hermes_variables()
    try:
        if args.measure is not None:
            print(json.dumps(asyncio.run(measure(args.measure)), indent=2))
            return 0
        texts = write_texts(args.limit)
        if args.compare:
            if not args.baseline or not args.candidate:
                raise ValueError("compare needs --baseline and --candidate interpreters")
            report = compare(
                args.baseline,
                args.candidate,
                args.rounds,
                texts,
                args.candidate_checkout,
            )
            print(json.dumps(report, indent=2))
            return 0
        print(
            json.dumps({"texts": str(texts), "items": len(ordinary_texts(args.limit))}, indent=2)
        )
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"speed bench failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
