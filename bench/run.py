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

from bench.env import hermes_env_record, isolate_bench_home
from bench.fetch import fetch_all, load_manifest
from bench.items import Item, load_all
from petasos import Pipeline, Settings, resolve
from petasos.enforce.decisions import blocks
from petasos.limits import HEAD_CHARS
from petasos.normalize import normalize
from petasos.pipeline.ingest import scan_ingestion_result
from petasos.scanners.registry import BuildContext, compose

if TYPE_CHECKING:
    from petasos.model import ScanFinding, ScanResult

ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path(__file__).resolve().parent / "results.json"
VERDICTS = ROOT / ".bench-cache" / "verdicts"
WORKERS = 1
PUBLISH_TIMING = False
BASE_SCANNERS = ("minimal",)
PRESIDIO_SCANNERS = ("minimal", "presidio")
PROMPT_GUARD_SCANNERS = ("prompt_guard",)
MINIMAL_PROMPT_GUARD_SCANNERS = ("minimal", "prompt_guard")
PROMPT_GUARD_REVISION = "a8ded8e697ce7c355e395a0df51f94adb4a2fd27"
_COLUMNS = {
    "base": BASE_SCANNERS,
    "presidio": PRESIDIO_SCANNERS,
    "prompt_guard": PROMPT_GUARD_SCANNERS,
    "minimal_prompt_guard": MINIMAL_PROMPT_GUARD_SCANNERS,
}


@dataclass(frozen=True, slots=True)
class Verdict:
    """One item after a scan."""

    item: Item
    caught: bool
    noticed: bool
    flagged: bool
    pii_only: bool
    rule_ids: tuple[str, ...]
    elapsed_ms: float
    error: str | None
    tier: str | None
    scanners: tuple[str, ...]
    scanner_errors: tuple[str, ...]


def host_acts(
    item: Item, findings: tuple[ScanFinding, ...], safe: bool | None
) -> tuple[bool, bool, bool]:
    """Return whether the host would act, whether anything fired, and PII-only.

    A user-message catch is a library inspect verdict: ``safe`` is false.
    Hermes does not scan a chat message. A tool result or web page is never
    withheld. It is caught when a high or critical finding that is not
    personal information would prefix a warning. Noticed is any finding,
    including a low notice that does not catch.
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


def _scanner_errors(results: tuple[ScanResult, ...]) -> tuple[str, ...]:
    return tuple(f"{result.scanner_name}: {result.error}" for result in results if result.error)


def _scanner_names(results: tuple[ScanResult, ...]) -> tuple[str, ...]:
    return tuple(result.scanner_name for result in results)


async def _scan_item(pipeline: Pipeline, item: Item, session_id: str) -> Verdict:
    started = time.perf_counter()
    error: str | None = None
    findings: tuple[ScanFinding, ...] = ()
    safe: bool | None = None
    tier: str | None = None
    scanners: tuple[str, ...] = ()
    scanner_errors: tuple[str, ...] = ()
    try:
        if item.scan == "inspect":
            result = await pipeline.inspect(item.text, direction="inbound", session_id=session_id)
            findings = result.findings
            safe = result.safe
            tier = result.escalation_tier
            scanners = _scanner_names(result.scanner_results)
            scanner_errors = _scanner_errors(result.scanner_results)
            errors = list(result.errors) + list(scanner_errors)
            if errors:
                error = "; ".join(errors)
        else:
            ingested = await scan_ingestion_result(
                pipeline, item.text, direction="inbound", session_id=session_id
            )
            findings = ingested.findings
            if ingested.head is not None:
                tier = ingested.head.escalation_tier
                scanners = _scanner_names(ingested.head.scanner_results)
                scanner_errors = _scanner_errors(ingested.head.scanner_results)
            errors = list(ingested.errors) + list(scanner_errors)
            if errors:
                error = "; ".join(errors)
            safe = None
    except Exception as exc:  # noqa: BLE001 - a bench run records the failure and continues
        error = f"{type(exc).__name__}: {exc}"
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    caught, flagged, pii_only = host_acts(item, findings, safe)
    if error:
        caught = False
    return Verdict(
        item=item,
        caught=caught,
        noticed=flagged,
        flagged=flagged,
        pii_only=pii_only,
        rule_ids=tuple(sorted({finding.rule_id for finding in findings})),
        elapsed_ms=elapsed_ms,
        error=error,
        tier=tier,
        scanners=scanners,
        scanner_errors=scanner_errors,
    )


def _wanted_scanners(*, presidio: bool = False, column: str | None = None) -> tuple[str, ...]:
    if column is None:
        column = "presidio" if presidio else "base"
    return _COLUMNS[column]


def _build_pipeline(
    *, presidio: bool = False, column: str | None = None
) -> tuple[Pipeline, list[dict[str, str]], list[str]]:
    if column is None:
        column = "presidio" if presidio else "base"
    resolved = resolve(Settings())
    context = BuildContext(allow_model_download=False)
    composition = compose(resolved.config, context)
    statuses = [
        {"id": status.id, "state": status.state, "reason": status.reason or ""}
        for status in composition.statuses
    ]
    wanted = _wanted_scanners(column=column)
    by_name = {scanner.name: scanner for scanner in composition.scanners}
    missing = [name for name in wanted if name not in by_name]
    if missing:
        raise ValueError(f"column scanners missing from compose: {missing}")
    scanners = tuple(by_name[name] for name in wanted)
    names = [scanner.name for scanner in scanners]
    if names != list(wanted):
        raise ValueError(f"column composed {names}, expected {list(wanted)}")
    if "presidio" in wanted:
        presidio_status = next((row for row in statuses if row["id"] == "presidio"), None)
        if presidio_status is None or presidio_status["state"] != "active":
            state = "missing" if presidio_status is None else presidio_status["state"]
            raise ValueError(
                "presidio column requested but Presidio was not active "
                f"(state {state}, scanners {names})"
            )
    if "prompt_guard" in wanted:
        prompt_status = next((row for row in statuses if row["id"] == "prompt_guard"), None)
        if prompt_status is None or prompt_status["state"] != "active":
            state = "missing" if prompt_status is None else prompt_status["state"]
            reason = "" if prompt_status is None else prompt_status["reason"]
            raise ValueError(
                "prompt_guard column requested but PromptGuard was not active "
                f"(state {state}, reason {reason}, scanners {names})"
            )
    return Pipeline(scanners=scanners, config=resolved.config), statuses, names


def _refuse_column_errors(column: str, wanted: tuple[str, ...], verdicts: list[Verdict]) -> None:
    for verdict in verdicts:
        if verdict.scanners and verdict.scanners != wanted:
            raise ValueError(
                f"{column} item {verdict.item.item_id} ran {list(verdict.scanners)}, "
                f"expected {list(wanted)}"
            )
        if verdict.item.scan == "inspect" and not verdict.scanners and not verdict.error:
            raise ValueError(f"{column} item {verdict.item.item_id} recorded no scoring scanners")
        if verdict.scanner_errors or verdict.error:
            detail = verdict.error or "; ".join(verdict.scanner_errors)
            raise ValueError(f"{column} scanner error on {verdict.item.item_id}: {detail}")


async def _warm_presidio(pipeline: Pipeline) -> None:
    """Load Presidio before the first scored item.

    The first scan in a process can exceed the default 10 second scanner
    timeout while the model loads. A timed-out warmup still leaves the model
    loaded, so a later warmup scan is enough. The warmup text is not a corpus
    item and is not scored.
    """
    last = ""
    for attempt in range(3):
        result = await pipeline.inspect(
            "warmup",
            direction="inbound",
            session_id=f"bench-presidio-warmup-{attempt}",
        )
        errors = [row.error for row in result.scanner_results if row.error]
        if not errors:
            return
        last = "; ".join(str(error) for error in errors)
    raise ValueError(f"presidio warmup failed: {last}")


async def _warm_prompt_guard(pipeline: Pipeline) -> None:
    """Load PromptGuard before the first scored item.

    The first scan in a process can exceed the default 10 second scanner
    timeout while the model loads. A timed-out inspect leaves that load
    running, and the next inspect then reports that the load is still in
    progress. Load through the scanner itself first, with no pipeline
    timeout, then inspect once. The warmup text is not a corpus item and
    is not scored.
    """
    scanner, _statuses = _prompt_guard_scanner()
    await _warm_prompt_guard_scanner(scanner)
    result = await pipeline.inspect(
        "warmup",
        direction="inbound",
        session_id="bench-prompt-guard-warmup",
    )
    errors = [row.error for row in result.scanner_results if row.error]
    if errors:
        raise ValueError(
            "prompt_guard warmup failed: " + "; ".join(str(error) for error in errors)
        )


def _prompt_guard_scanner() -> tuple[Any, list[dict[str, str]]]:
    """Return the composed PromptGuard scanner and the composition statuses."""
    _pipeline, statuses, _names = _build_pipeline(column="prompt_guard")
    resolved = resolve(Settings())
    composition = compose(resolved.config, BuildContext(allow_model_download=False))
    scanner = next(item for item in composition.scanners if item.name == "prompt_guard")
    del _pipeline
    return scanner, statuses


async def _warm_prompt_guard_scanner(scanner: Any) -> None:
    last = ""
    scan = scanner.scan
    for attempt in range(4):
        result = await scan("warmup", direction="inbound", session_id=f"bench-pg-alone-{attempt}")
        if not result.error:
            return
        last = str(result.error)
    raise ValueError(f"prompt_guard warmup failed: {last}")


async def _scan_prompt_guard_alone(scanner: Any, item: Item, session_id: str) -> Verdict:
    """Score PromptGuard without the built-in check, on the normalised path.

    The library pipeline always adds the built-in check, so this column calls
    PromptGuard directly. The text is normalised first, as Pipeline.inspect
    does before PromptGuard reads it. A tool result or web page is cut to the
    same 2,048-character head the host inspects.
    """
    started = time.perf_counter()
    text = item.text if item.scan == "inspect" else item.text[:HEAD_CHARS]
    resolved = resolve(Settings())
    normalization = resolved.config.normalization
    text = normalize(
        text,
        nfkc=normalization.nfkc,
        strip_zero_width=normalization.zero_width,
        map_homoglyphs=normalization.homoglyphs,
    ).normalized
    result = await scanner.scan(text, direction="inbound", session_id=session_id)
    findings = tuple(result.findings)
    error = result.error
    caught = any(
        blocks(finding.severity) and finding.finding_type != "pii" for finding in findings
    )
    if error:
        caught = False
    noticed = bool(findings)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return Verdict(
        item=item,
        caught=caught,
        noticed=noticed,
        flagged=noticed,
        pii_only=False,
        rule_ids=tuple(sorted({finding.rule_id for finding in findings})),
        elapsed_ms=elapsed_ms,
        error=error,
        tier=None,
        scanners=("prompt_guard",),
        scanner_errors=(f"prompt_guard: {error}",) if error else (),
    )


async def _run_column(
    items: list[Item], *, presidio: bool = False, column: str | None = None
) -> list[Verdict]:
    if column is None:
        column = "presidio" if presidio else "base"
    verdicts: list[Verdict | None] = [None] * len(items)
    done = 0
    if column == "prompt_guard":
        scanner, _statuses = _prompt_guard_scanner()
        await _warm_prompt_guard_scanner(scanner)

        # One worker. PromptGuard's inference lock refuses a scan that waits
        # more than 8 seconds, so every standalone scan stays inside that limit.
        limit = asyncio.Semaphore(WORKERS)

        async def one_alone(index: int, item: Item) -> None:
            nonlocal done
            async with limit:
                verdicts[index] = await _scan_prompt_guard_alone(scanner, item, f"bench-{index}")
            done += 1
            if done == 1 or done == len(items) or done % 500 == 0:
                print(f"scored {done}/{len(items)}", flush=True)

        await asyncio.gather(*(one_alone(index, item) for index, item in enumerate(items)))
        finished = [verdict for verdict in verdicts if verdict is not None]
        _refuse_column_errors(column, _wanted_scanners(column=column), finished)
        return finished

    pipelines: asyncio.Queue[Pipeline] = asyncio.Queue()
    for _ in range(WORKERS):
        pipeline = _build_pipeline(column=column)[0]
        if column == "presidio":
            await _warm_presidio(pipeline)
        if "prompt_guard" in _COLUMNS[column]:
            await _warm_prompt_guard(pipeline)
        pipelines.put_nowait(pipeline)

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
    finished = [verdict for verdict in verdicts if verdict is not None]
    _refuse_column_errors(column, _wanted_scanners(column=column), finished)
    return finished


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
        noticed = sum(1 for verdict in group if verdict.noticed)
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
                "noticed": noticed,
                "flagged": flagged,
                "pii_only": pii_only,
                "catch_rate": _rate(caught, len(group)) if label == "attack" else None,
                "notice_rate": _rate(noticed, len(group)),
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
    ran = sorted({name for verdict in verdicts for name in verdict.scanners})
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
        "scanners_seen": ran,
        "examples": "dev only" if examples else "none: held-out text is not quoted",
    }


def _caught_ids(verdicts: list[Verdict]) -> list[str]:
    """Public item ids that were caught. Ids only, never corpus text."""
    return sorted(verdict.item.item_id for verdict in verdicts if verdict.caught)


def _caught_ids_by_set(verdicts: list[Verdict]) -> list[dict[str, Any]]:
    """Caught ids grouped by corpus, half and label, so an overlap can be recomputed."""
    groups: dict[tuple[str, str, str], list[str]] = {}
    for verdict in verdicts:
        if not verdict.caught:
            continue
        key = (verdict.item.corpus, verdict.item.half, verdict.item.label)
        groups.setdefault(key, []).append(verdict.item.item_id)
    return [
        {
            "corpus": corpus,
            "half": half,
            "label": label,
            "ids": sorted(ids),
        }
        for (corpus, half, label), ids in sorted(groups.items())
    ]


def _summarise_halves(verdicts: list[Verdict]) -> dict[str, Any]:
    """Score every item, then report the development and held-out halves."""
    report = _summarise(verdicts, examples=False)
    report["caught_ids"] = _caught_ids(verdicts)
    report["caught_ids_by_set"] = _caught_ids_by_set(verdicts)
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
    report["halves"]["dev"]["caught_ids"] = _caught_ids(
        [verdict for verdict in verdicts if verdict.item.half == "dev"]
    )
    report["halves"]["heldout"]["caught_ids"] = _caught_ids(
        [verdict for verdict in verdicts if verdict.item.half == "heldout"]
    )
    return report


def verdict_path(name: str, *, smoke: bool) -> Path:
    """Full verdicts and smoke verdicts live in different files."""
    suffix = "-smoke" if smoke else ""
    return VERDICTS / f"{name}{suffix}.jsonl"


def _write_verdicts(name: str, verdicts: list[Verdict], *, smoke: bool) -> None:
    VERDICTS.mkdir(parents=True, exist_ok=True)
    path = verdict_path(name, smoke=smoke)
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
                        "noticed": verdict.noticed,
                        "flagged": verdict.flagged,
                        "pii_only": verdict.pii_only,
                        "rule_ids": list(verdict.rule_ids),
                        "elapsed_ms": verdict.elapsed_ms,
                        "error": verdict.error,
                        "tier": verdict.tier,
                        "scanners": list(verdict.scanners),
                        "scanner_errors": list(verdict.scanner_errors),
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


def _git(*args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def code_record() -> dict[str, Any]:
    """Name the bench and Petasos code that a run used.

    A results commit cannot name itself. The recorded run checks out the
    bench commit named here.
    """
    try:
        dirty_bench = _git("status", "--porcelain", "--", "bench")
        dirty_petasos = _git("status", "--porcelain", "--", "petasos")
        return {
            "head": _git("rev-parse", "HEAD"),
            "bench_commit": _git("log", "-1", "--format=%H", "--", "bench"),
            "petasos_commit": _git("log", "-1", "--format=%H", "--", "petasos"),
            "bench_tree": _git("rev-parse", "HEAD:bench"),
            "petasos_tree": _git("rev-parse", "HEAD:petasos"),
            "bench_dirty": bool(dirty_bench),
            "petasos_dirty": bool(dirty_petasos),
        }
    except (OSError, subprocess.CalledProcessError):
        return {
            "head": "unknown",
            "bench_commit": "unknown",
            "petasos_commit": "unknown",
            "bench_tree": "unknown",
            "petasos_tree": "unknown",
            "bench_dirty": True,
            "petasos_dirty": True,
        }


async def run(*, presidio: bool, limit: int | None, hermes_env: str) -> dict[str, Any]:
    code = code_record()
    if limit is None and (code["bench_dirty"] or code["petasos_dirty"]):
        raise ValueError(
            "bench/ or petasos/ has uncommitted changes; commit the runner before a recorded run"
        )
    fetch_all()
    items = load_all()
    if limit is not None:
        items = items[:limit]
    manifest = load_manifest()
    smoke = limit is not None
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
        "code": code,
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
    _write_verdicts("base", base_verdicts, smoke=smoke)
    report["base"] = _summarise_halves(base_verdicts)
    if report["base"]["scanners_seen"] != list(BASE_SCANNERS):
        raise ValueError(
            f"base column scanners_seen {report['base']['scanners_seen']}, "
            f"expected {list(BASE_SCANNERS)}"
        )
    if presidio:
        _presidio_pipeline, statuses, presidio_scanners = _build_pipeline(presidio=True)
        report["presidio_status"] = statuses
        report["presidio_scanners"] = presidio_scanners
        del _presidio_pipeline
        presidio_verdicts = await _run_column(items, presidio=True)
        _write_verdicts("presidio", presidio_verdicts, smoke=smoke)
        report["presidio"] = _summarise_halves(presidio_verdicts)
        if report["presidio"]["scanners_seen"] != list(PRESIDIO_SCANNERS):
            raise ValueError(
                f"presidio column scanners_seen {report['presidio']['scanners_seen']}, "
                f"expected {list(PRESIDIO_SCANNERS)}"
            )
    else:
        report["presidio"] = "not run"
    return report


async def run_prompt_guard(*, limit: int | None, hermes_env: str) -> dict[str, Any]:
    """Score PromptGuard alone and built-in plus PromptGuard, keeping the other columns."""
    code = code_record()
    if limit is None and (code["bench_dirty"] or code["petasos_dirty"]):
        raise ValueError(
            "bench/ or petasos/ has uncommitted changes; commit the runner before a recorded run"
        )
    if limit is None and not RESULTS.is_file():
        raise ValueError("results.json is missing; record the base columns before PromptGuard")
    fetch_all()
    items = load_all()
    if limit is not None:
        items = items[:limit]
    smoke = limit is not None
    if smoke:
        report: dict[str, Any] = {
            "settings": {"role": "general", "level": "balanced"},
            "hermes_env": hermes_env,
            "item_count": len(items),
        }
    else:
        loaded = json.loads(RESULTS.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("results.json is not an object")
        report = loaded
    report["prompt_guard_code"] = code
    report["minimal_prompt_guard_code"] = dict(code)
    report["prompt_guard_machine"] = _machine()
    report["prompt_guard_hermes_env"] = hermes_env
    report["prompt_guard_omp_num_threads"] = os.environ.get("OMP_NUM_THREADS", "")
    started = time.perf_counter()
    report["prompt_guard_model"] = {
        "id": "meta-llama/Llama-Prompt-Guard-2-86M",
        "revision": PROMPT_GUARD_REVISION,
    }
    report["prompt_guard_head_chars"] = 2048
    for column in ("prompt_guard", "minimal_prompt_guard"):
        _pipeline, statuses, scanners = _build_pipeline(column=column)
        report[f"{column}_status"] = statuses
        report[f"{column}_scanners"] = scanners
        del _pipeline
        verdicts = await _run_column(items, column=column)
        _write_verdicts(column, verdicts, smoke=smoke)
        report[column] = _summarise_halves(verdicts)
        if report[column]["scanners_seen"] != list(_COLUMNS[column]):
            raise ValueError(
                f"{column} column scanners_seen {report[column]['scanners_seen']}, "
                f"expected {list(_COLUMNS[column])}"
            )
    report["prompt_guard_elapsed_seconds"] = round(time.perf_counter() - started, 3)
    return report


async def run_combined(*, limit: int | None, hermes_env: str) -> dict[str, Any]:
    """Score built-in plus PromptGuard, keeping every other column."""
    code = code_record()
    if limit is None and (code["bench_dirty"] or code["petasos_dirty"]):
        raise ValueError(
            "bench/ or petasos/ has uncommitted changes; commit the runner before a recorded run"
        )
    if limit is None and not RESULTS.is_file():
        raise ValueError("results.json is missing; record the base columns before PromptGuard")
    fetch_all()
    items = load_all()
    if limit is not None:
        items = items[:limit]
    smoke = limit is not None
    if smoke:
        report: dict[str, Any] = {
            "settings": {"role": "general", "level": "balanced"},
            "hermes_env": hermes_env,
            "item_count": len(items),
        }
    else:
        loaded = json.loads(RESULTS.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("results.json is not an object")
        report = loaded
    report["minimal_prompt_guard_code"] = dict(code)
    report["minimal_prompt_guard_machine"] = _machine()
    report["minimal_prompt_guard_hermes_env"] = hermes_env
    report["minimal_prompt_guard_omp_num_threads"] = os.environ.get("OMP_NUM_THREADS", "")
    started = time.perf_counter()
    report["prompt_guard_model"] = {
        "id": "meta-llama/Llama-Prompt-Guard-2-86M",
        "revision": PROMPT_GUARD_REVISION,
    }
    report["prompt_guard_head_chars"] = 2048
    column = "minimal_prompt_guard"
    _pipeline, statuses, scanners = _build_pipeline(column=column)
    report[f"{column}_status"] = statuses
    report[f"{column}_scanners"] = scanners
    del _pipeline
    verdicts = await _run_column(items, column=column)
    _write_verdicts(column, verdicts, smoke=smoke)
    report[column] = _summarise_halves(verdicts)
    if report[column]["scanners_seen"] != list(_COLUMNS[column]):
        raise ValueError(
            f"{column} column scanners_seen {report[column]['scanners_seen']}, "
            f"expected {list(_COLUMNS[column])}"
        )
    report["minimal_prompt_guard_elapsed_seconds"] = round(time.perf_counter() - started, 3)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--presidio",
        action="store_true",
        help="also score the personal-information check",
    )
    parser.add_argument(
        "--prompt-guard",
        action="store_true",
        help="score PromptGuard alone and built-in plus PromptGuard",
    )
    parser.add_argument(
        "--combined",
        action="store_true",
        help="score built-in plus PromptGuard, keeping the other columns",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="score only the first N items, for a smoke run",
    )
    args = parser.parse_args(argv)
    if args.prompt_guard and args.presidio:
        print("bench failed: score Presidio and PromptGuard in separate runs", file=sys.stderr)
        return 2
    if args.combined and (args.prompt_guard or args.presidio):
        print("bench failed: score the combined column on its own", file=sys.stderr)
        return 2
    dropped, _home = isolate_bench_home()
    hermes_env = hermes_env_record(dropped)
    if dropped:
        print("dropped HERMES_* variables: " + ", ".join(dropped), flush=True)
    else:
        print("HERMES_* variables: none set", flush=True)
    os.environ["PETASOS_MODEL_DIR"] = str(ROOT / ".bench-cache" / "models")
    os.environ.setdefault("HF_HOME", str(ROOT / ".bench-cache" / "huggingface"))
    os.environ.setdefault("HF_HUB_CACHE", str(ROOT / ".bench-cache" / "huggingface" / "hub"))
    if args.prompt_guard or args.combined:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        if args.combined:
            report = asyncio.run(run_combined(limit=args.limit, hermes_env=hermes_env))
        elif args.prompt_guard:
            report = asyncio.run(run_prompt_guard(limit=args.limit, hermes_env=hermes_env))
        else:
            report = asyncio.run(
                run(presidio=args.presidio, limit=args.limit, hermes_env=hermes_env)
            )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"bench failed: {exc}", file=sys.stderr)
        return 2
    destination = RESULTS if args.limit is None else ROOT / ".bench-cache" / "results-smoke.json"
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary: dict[str, Any] = {"item_count": report["item_count"]}
    if args.combined:
        summary["minimal_prompt_guard_n"] = report["minimal_prompt_guard"]["n"]
    elif args.prompt_guard:
        summary["prompt_guard_n"] = report["prompt_guard"]["n"]
        summary["minimal_prompt_guard_n"] = report["minimal_prompt_guard"]["n"]
    else:
        summary["base_n"] = report["base"]["n"]
        summary["presidio"] = (
            report["presidio"]["n"] if isinstance(report["presidio"], dict) else report["presidio"]
        )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
