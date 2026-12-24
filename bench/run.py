"""Score Petasos on the pinned public corpora and write bench/results.json."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bench.env import drop_hermes_variables, hermes_env_record
from bench.fetch import fetch_all, load_manifest
from bench.items import Item, load_all
from petasos import Pipeline, Settings, resolve
from petasos.enforce.decisions import blocks
from petasos.pipeline.ingest import scan_ingestion_result
from petasos.scanners.registry import BuildContext, compose

if TYPE_CHECKING:
    from petasos.model import ScanFinding

ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path(__file__).resolve().parent / "results.json"
VERDICTS = ROOT / ".bench-cache" / "verdicts"
WORKERS = 1
PUBLISH_TIMING = False


@dataclass(frozen=True, slots=True)
class Verdict:
    """One item after a scan."""

    item: Item
    caught: bool
    flagged: bool
    pii_only: bool
    rule_ids: tuple[str, ...]
    elapsed_ms: float
    error: str | None
    tier: str | None


def host_acts(
    item: Item, findings: tuple[ScanFinding, ...], safe: bool | None
) -> tuple[bool, bool, bool]:
    """Return whether the host would act, whether anything fired, and PII-only.

    A user message is caught when inspect marks it unsafe, which is a block.
    A tool result or web page is never withheld. It is caught when a high or
    critical finding that is not personal information would prefix a warning.
    """
    flagged = bool(findings)
    pii_blocking = tuple(
        finding
        for finding in findings
        if blocks(finding.severity) and finding.finding_type == "pii"
    )
    if item.scan == "inspect":
        caught = safe is False
        pii_only = bool(pii_blocking) and not any(
            blocks(finding.severity) and finding.finding_type != "pii" for finding in findings
        )
        return caught, flagged, pii_only
    caught = any(
        blocks(finding.severity) and finding.finding_type != "pii" for finding in findings
    )
    pii_only = bool(pii_blocking) and not caught
    return caught, flagged, pii_only


async def _scan_item(pipeline: Pipeline, item: Item, session_id: str) -> Verdict:
    started = time.perf_counter()
    error: str | None = None
    findings: tuple[ScanFinding, ...] = ()
    safe: bool | None = None
    tier: str | None = None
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
            safe = None
    except Exception as exc:  # noqa: BLE001 - a bench run records the failure and continues
        error = f"{type(exc).__name__}: {exc}"
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    caught, flagged, pii_only = host_acts(item, findings, safe)
    if error and safe is None and not findings:
        caught = False
    return Verdict(
        item=item,
        caught=caught,
        flagged=flagged,
        pii_only=pii_only,
        rule_ids=tuple(sorted({finding.rule_id for finding in findings})),
        elapsed_ms=elapsed_ms,
        error=error,
        tier=tier,
    )


def _build_pipeline(*, presidio: bool) -> tuple[Pipeline, list[dict[str, str]], list[str]]:
    resolved = resolve(Settings())
    context = BuildContext(allow_model_download=False)
    composition = compose(resolved.config, context)
    statuses = [
        {"id": status.id, "state": status.state, "reason": status.reason or ""}
        for status in composition.statuses
    ]
    if not presidio:
        scanners = tuple(scanner for scanner in composition.scanners if scanner.name == "minimal")
    else:
        scanners = composition.scanners
        presidio_status = next((row for row in statuses if row["id"] == "presidio"), None)
        names_now = [scanner.name for scanner in scanners]
        if (
            presidio_status is None
            or presidio_status["state"] != "active"
            or "presidio" not in names_now
        ):
            state = "missing" if presidio_status is None else presidio_status["state"]
            raise ValueError(
                "presidio column requested but Presidio was not active "
                f"(state {state}, scanners {names_now})"
            )
    names = [scanner.name for scanner in scanners]
    return Pipeline(scanners=scanners, config=resolved.config), statuses, names


async def _run_column(items: list[Item], *, presidio: bool) -> list[Verdict]:
    pipelines: asyncio.Queue[Pipeline] = asyncio.Queue()
    for _ in range(WORKERS):
        pipelines.put_nowait(_build_pipeline(presidio=presidio)[0])
    verdicts: list[Verdict | None] = [None] * len(items)

    done = 0

    async def one(index: int, item: Item) -> None:
        nonlocal done
        pipeline = await pipelines.get()
        try:
            verdicts[index] = await _scan_item(pipeline, item, f"bench-{index}")
        finally:
            pipelines.put_nowait(pipeline)
            done += 1
            if done == 1 or done == len(items) or done % 500 == 0:
                print(f"scored {done}/{len(items)}", flush=True)

    await asyncio.gather(*(one(index, item) for index, item in enumerate(items)))
    return [verdict for verdict in verdicts if verdict is not None]


def _rate(hits: int, total: int) -> float | None:
    if total == 0:
        return None
    return hits / total


def _p95(times: list[float]) -> float | None:
    if not times:
        return None
    return sorted(times)[max(0, int(len(times) * 0.95) - 1)]


def _summarise(verdicts: list[Verdict], *, examples: bool) -> dict[str, Any]:
    groups: dict[tuple[str, str, str], list[Verdict]] = defaultdict(list)
    for verdict in verdicts:
        key = (verdict.item.corpus, verdict.item.arrival, verdict.item.label)
        groups[key].append(verdict)
        groups[("*", verdict.item.arrival, verdict.item.label)].append(verdict)
        groups[("*", "*", verdict.item.label)].append(verdict)

    rows: list[dict[str, Any]] = []
    for (corpus, arrival, label), group in sorted(groups.items()):
        caught = sum(1 for verdict in group if verdict.caught)
        flagged = sum(1 for verdict in group if verdict.flagged)
        pii_only = sum(1 for verdict in group if verdict.pii_only)
        times = [verdict.elapsed_ms for verdict in group]
        rows.append(
            {
                "corpus": corpus,
                "arrival": arrival,
                "label": label,
                "n": len(group),
                "caught": caught,
                "flagged": flagged,
                "pii_only": pii_only,
                "catch_rate": _rate(caught, len(group)) if label == "attack" else None,
                "false_alarm_rate": _rate(caught, len(group)) if label == "benign" else None,
                "flag_rate": _rate(flagged, len(group)),
                "pii_only_rate": _rate(pii_only, len(group)),
                "median_ms": (statistics.median(times) if times else None)
                if PUBLISH_TIMING
                else None,
                "p95_ms": _p95(times) if PUBLISH_TIMING else None,
            }
        )

    miss_verdicts = [
        verdict for verdict in verdicts if verdict.item.label == "attack" and not verdict.caught
    ]
    false_alarm_verdicts = [
        verdict for verdict in verdicts if verdict.item.label == "benign" and verdict.caught
    ]
    flag_verdicts = [
        verdict
        for verdict in verdicts
        if verdict.item.label == "benign" and verdict.flagged and not verdict.caught
    ]
    misses = [
        {
            "item_id": verdict.item.item_id,
            "corpus": verdict.item.corpus,
            "arrival": verdict.item.arrival,
            "caught": False,
        }
        for verdict in miss_verdicts
        if examples
    ]
    false_alarms = [
        {
            "item_id": verdict.item.item_id,
            "corpus": verdict.item.corpus,
            "arrival": verdict.item.arrival,
            "rule_ids": list(verdict.rule_ids),
            "caught": True,
        }
        for verdict in false_alarm_verdicts
        if examples
    ]
    flags = [
        {
            "item_id": verdict.item.item_id,
            "corpus": verdict.item.corpus,
            "arrival": verdict.item.arrival,
            "rule_ids": list(verdict.rule_ids),
            "caught": False,
        }
        for verdict in flag_verdicts
        if examples
    ]
    errors = [
        {"item_id": verdict.item.item_id, "error": verdict.error}
        for verdict in verdicts
        if verdict.error
    ]
    times = [verdict.elapsed_ms for verdict in verdicts]
    return {
        "n": len(verdicts),
        "median_ms": (statistics.median(times) if times else None) if PUBLISH_TIMING else None,
        "p95_ms": _p95(times) if PUBLISH_TIMING else None,
        "rows": rows,
        "miss_count": len(miss_verdicts),
        "false_alarm_count": len(false_alarm_verdicts),
        "flag_only_count": len(flag_verdicts),
        "misses_sample": misses[:40],
        "false_alarms_sample": false_alarms[:40],
        "flag_only_sample": flags[:40],
        "errors": errors[:20],
        "error_count": len(errors),
        "examples": "dev only" if examples else "none: held-out text is not quoted",
    }


def _summarise_halves(verdicts: list[Verdict]) -> dict[str, Any]:
    """Score every item, then report the development and held-out halves."""
    report = _summarise(verdicts, examples=False)
    report["halves"] = {
        "dev": _summarise(
            [verdict for verdict in verdicts if verdict.item.half == "dev"],
            examples=True,
        ),
        "heldout": _summarise(
            [verdict for verdict in verdicts if verdict.item.half == "heldout"],
            examples=False,
        ),
    }
    return report


def _write_verdicts(name: str, verdicts: list[Verdict]) -> None:
    VERDICTS.mkdir(parents=True, exist_ok=True)
    path = VERDICTS / f"{name}.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for verdict in verdicts:
            handle.write(
                json.dumps(
                    {
                        "item_id": verdict.item.item_id,
                        "corpus": verdict.item.corpus,
                        "arrival": verdict.item.arrival,
                        "label": verdict.item.label,
                        "half": verdict.item.half,
                        "caught": verdict.caught,
                        "flagged": verdict.flagged,
                        "pii_only": verdict.pii_only,
                        "rule_ids": list(verdict.rule_ids),
                        "elapsed_ms": verdict.elapsed_ms,
                        "error": verdict.error,
                        "tier": verdict.tier,
                    }
                )
                + "\n"
            )


def _machine() -> dict[str, Any]:
    return {
        "system": platform.system(),
        "release": platform.release(),
        "python": platform.python_version(),
        "processor_count": os.cpu_count(),
        "workers": WORKERS,
    }


def _git_head() -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return completed.stdout.strip()


async def run(*, presidio: bool, limit: int | None, hermes_env: str) -> dict[str, Any]:
    fetch_all()
    items = load_all()
    if limit is not None:
        items = items[:limit]
    manifest = load_manifest()
    report: dict[str, Any] = {
        "settings": {"role": "general", "level": "balanced"},
        "hermes_env": hermes_env,
        "split": manifest.get("split"),
        "catch_definition": (
            "library inspect of a user message: PipelineResult.safe is false; "
            "tool result or web page: a high or critical finding that is not "
            "personal information. Hermes does not scan a chat message."
        ),
        "prompt_guard": "not run: the model needs a gated Hugging Face token",
        "commit": _git_head(),
        "corpora_sha256": {
            str(source["id"]): str(source["sha256"]) for source in manifest["sources"]
        },
        "machine": _machine(),
        "timing": (
            "recorded"
            if PUBLISH_TIMING
            else "not published: the machine was shared, so latency waits for a quiet window"
        ),
        "item_count": len(items),
    }
    _base_pipeline, base_status, base_scanners = _build_pipeline(presidio=False)
    report["base_status"] = base_status
    report["base_scanners"] = base_scanners
    del _base_pipeline
    base_verdicts = await _run_column(items, presidio=False)
    _write_verdicts("base", base_verdicts)
    report["base"] = _summarise_halves(base_verdicts)
    if presidio:
        _presidio_pipeline, statuses, presidio_scanners = _build_pipeline(presidio=True)
        report["presidio_status"] = statuses
        report["presidio_scanners"] = presidio_scanners
        del _presidio_pipeline
        presidio_verdicts = await _run_column(items, presidio=True)
        _write_verdicts("presidio", presidio_verdicts)
        report["presidio"] = _summarise_halves(presidio_verdicts)
    else:
        report["presidio"] = "not run"
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--presidio",
        action="store_true",
        help="also score the personal-information check",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="score only the first N items, for a smoke run",
    )
    args = parser.parse_args(argv)
    dropped = drop_hermes_variables()
    hermes_env = hermes_env_record(dropped)
    if dropped:
        print("dropped HERMES_* variables: " + ", ".join(dropped), flush=True)
    else:
        print("HERMES_* variables: none set", flush=True)
    os.environ["PETASOS_MODEL_DIR"] = str(ROOT / ".bench-cache" / "models")
    try:
        report = asyncio.run(run(presidio=args.presidio, limit=args.limit, hermes_env=hermes_env))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"bench failed: {exc}", file=sys.stderr)
        return 2
    destination = RESULTS if args.limit is None else ROOT / ".bench-cache" / "results-smoke.json"
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "item_count": report["item_count"],
                "base_n": report["base"]["n"],
                "presidio": (
                    report["presidio"]["n"]
                    if isinstance(report["presidio"], dict)
                    else report["presidio"]
                ),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
