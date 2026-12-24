"""Time the installed MinimalScanner. This file imports Petasos, not the bench."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

MILLION = 1_000_000


def ms_per_million(elapsed_ms: float, characters: int) -> float:
    if characters <= 0:
        raise ValueError("character count must be positive")
    return elapsed_ms * MILLION / characters


async def measure(path: Path) -> dict[str, Any]:
    from petasos.scanners.minimal import MinimalScanner

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not payload:
        raise ValueError("ordinary text file is empty")
    scanner = MinimalScanner()
    first = payload[0]
    if not isinstance(first, dict) or not isinstance(first.get("text"), str):
        raise ValueError("ordinary text row is missing text")
    await scanner.scan(first["text"], direction="inbound", session_id="speed-warmup")
    characters = 0
    started = time.perf_counter()
    for index, row in enumerate(payload):
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise ValueError("ordinary text row is missing text")
        text = row["text"]
        characters += len(text)
        result = await scanner.scan(text, direction="inbound", session_id=f"speed-{index}")
        if result.error:
            raise ValueError(f"minimal scanner error on ordinary item {index}")
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    import petasos

    return {
        "petasos_file": str(Path(petasos.__file__).resolve()),
        "items": len(payload),
        "characters": characters,
        "elapsed_ms": round(elapsed_ms, 3),
        "ms_per_million": round(ms_per_million(elapsed_ms, characters), 3),
    }


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: speed_measure.py TEXTS.json", file=sys.stderr)
        return 2
    try:
        print(json.dumps(asyncio.run(measure(Path(args[0]))), indent=2))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"speed measure failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
