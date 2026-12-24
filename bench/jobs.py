"""Score the benign corpora at every built-in job and strictness.

This is a report harness. It does not change rules.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from bench.env import isolate_bench_home
from bench.fetch import fetch_all
from bench.items import Item, load_all
from bench.run import WORKERS, code_record, host_acts
from petasos import Pipeline, Settings, resolve
from petasos.config.layers import LEVEL_NAMES, ROLE_NAMES
from petasos.pipeline.ingest import scan_ingestion_result
from petasos.scanners.registry import BuildContext, compose

ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path(__file__).resolve().parent / "jobs.json"


def _pipeline(role: str, level: str) -> Pipeline:
    resolved = resolve(Settings(role=role, level=level))
    composition = compose(resolved.config, BuildContext(allow_model_download=False))
    scanners = tuple(scanner for scanner in composition.scanners if scanner.name == "minimal")
    return Pipeline(scanners=scanners, config=resolved.config)


async def _scan(pipeline: Pipeline, item: Item, session_id: str) -> dict[str, Any]:
    findings: tuple[Any, ...] = ()
    safe: bool | None = None
    tier: str | None = None
    error: str | None = None
    try:
        if item.scan == "inspect":
            result = await pipeline.inspect(item.text, direction="inbound", session_id=session_id)
            findings = result.findings
            safe = result.safe
            tier = result.escalation_tier
            if result.errors:
                error = "; ".join(result.errors)
        else:
            ingested = await scan_ingestion_result(
                pipeline, item.text, direction="inbound", session_id=session_id
            )
            findings = ingested.findings
            if ingested.head is not None:
                tier = ingested.head.escalation_tier
            if ingested.errors:
                error = "; ".join(ingested.errors)
    except Exception as exc:  # noqa: BLE001 - a bench run records the failure and continues
        error = f"{type(exc).__name__}: {exc}"
    caught, flagged, _pii_only = host_acts(item, findings, safe)
    return {
        "item_id": item.item_id,
        "corpus": item.corpus,
        "arrival": item.arrival,
        "half": item.half,
        "caught": caught,
        "flagged": flagged,
        "tier": tier or "none",
        "rule_ids": sorted({finding.rule_id for finding in findings}),
        "error": error,
    }


async def run() -> dict[str, Any]:
    fetch_all()
    items = [item for item in load_all() if item.label == "benign"]
    table: list[dict[str, Any]] = []
    default_flags: dict[str, list[dict[str, str]]] = defaultdict(list)
    default_rule_counts: dict[str, int] = defaultdict(int)
    default_corpus_flags: dict[str, int] = defaultdict(int)
    for role in ROLE_NAMES:
        for level in LEVEL_NAMES:
            pipeline = _pipeline(role, level)
            rows: list[dict[str, Any]] = []
            for index, item in enumerate(items):
                rows.append(await _scan(pipeline, item, f"jobs-{role}-{level}-{index}"))
                if (index + 1) % 500 == 0:
                    print(f"{role}/{level} {index + 1}/{len(items)}", flush=True)
            flagged = sum(1 for row in rows if row["flagged"])
            caught = sum(1 for row in rows if row["caught"])
            tiers = {
                name: sum(1 for row in rows if row["tier"] == name)
                for name in ("none", "tier1", "tier2", "tier3")
            }
            halves = {}
            for half_name in ("dev", "heldout"):
                half_rows = [row for row in rows if row["half"] == half_name]
                halves[half_name] = {
                    "n": len(half_rows),
                    "noticed": sum(1 for row in half_rows if row["flagged"]),
                    "flagged": sum(1 for row in half_rows if row["flagged"]),
                    "caught": sum(1 for row in half_rows if row["caught"]),
                    "tiers": {
                        name: sum(1 for row in half_rows if row["tier"] == name)
                        for name in ("none", "tier1", "tier2", "tier3")
                    },
                }
            table.append(
                {
                    "role": role,
                    "level": level,
                    "n": len(rows),
                    "noticed": flagged,
                    "flagged": flagged,
                    "caught": caught,
                    "tiers": tiers,
                    "errors": sum(1 for row in rows if row["error"]),
                    "halves": halves,
                }
            )
            if role == "general" and level == "balanced":
                for row in rows:
                    if not row["flagged"]:
                        continue
                    default_corpus_flags[row["corpus"]] += 1
                    for rule_id in row["rule_ids"]:
                        default_rule_counts[rule_id] += 1
                    if row["half"] != "dev":
                        continue
                    for rule_id in row["rule_ids"]:
                        if len(default_flags[rule_id]) >= 3:
                            continue
                        default_flags[rule_id].append(
                            {
                                "item_id": row["item_id"],
                                "corpus": row["corpus"],
                                "rule_id": rule_id,
                            }
                        )
            print(f"{role}/{level} noticed={flagged} caught={caught}", flush=True)
    return {
        "workers": WORKERS,
        "settings": "every built-in job at every strictness, base install",
        "code": code_record(),
        "benign_n": len(items),
        "table": table,
        "default_rule_examples": dict(default_flags),
        "default_rule_counts": dict(sorted(default_rule_counts.items())),
        "default_corpus_flags": dict(sorted(default_corpus_flags.items())),
        "default_glaive_flags": default_corpus_flags.get("glaive-function-calling", 0),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    dropped, _home = isolate_bench_home()
    if dropped:
        print("dropped HERMES_* variables: " + ", ".join(dropped), flush=True)
    try:
        report = asyncio.run(run())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"jobs bench failed: {exc}", file=sys.stderr)
        return 2
    RESULTS.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"benign_n": report["benign_n"], "cells": len(report["table"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
