"""Tool results and the bookkeeping after a call finishes.

A result scan never withholds the text. An incomplete scan adds an unverified
notice under the live failure policy. Taint is recorded only for a finished
call that has a stable session.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from petasos.enforce.core import Core, Phase
from petasos.enforce.decisions import (
    RESULT_SCAN_ERROR_REASON,
    annotate_ingestion,
    blocks,
    is_ingestion,
    match_source_namespace,
)
from petasos.guard.tools import NON_INGESTING_TOOLS
from petasos.limits import MAX_PARAM_TEXT_LEN
from petasos.normalize import canonicalize_tool_name
from petasos.pipeline.ingest import scan_ingestion_result, scan_text_again, with_more_findings
from petasos.scanners.model_check import fault_of
from petasos.session.escalation import evaluate_tier

if TYPE_CHECKING:
    from petasos.enforce.types import ToolCall
    from petasos.scanners.model_check import ModelFault

logger = logging.getLogger("petasos.enforce")

_NON_INGESTING = frozenset(
    canon for canon in (canonicalize_tool_name(name) for name in NON_INGESTING_TOOLS) if canon
)
_DEFAULT_TIMEOUT = 10.0
_JSON_START = re.compile(r'\s*[{\["]')
_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_LINE_BREAKS = {"n": " \n", "r": " \r"}
# A string in a JSON document. The scanned prefix may end inside the last one.
_JSON_STRING = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)("?)', re.DOTALL)
# The start of a string that holds an object or a list, as the string is written.
_JSON_INSIDE = re.compile(r"(?:\s|\\[nrt])*[{\[]")
# The same start for a string one document further in, and a line break in each.
_JSON_INSIDE_TWICE = re.compile(r'\\"\s{0,8}[{\[]')
_ESCAPED_ESCAPE = re.compile(r"\\\\[nr]")
_INNER_BREAK = re.compile(r"(?<!\\)\\\\([nr])")
_INNERMOST_BREAK = re.compile(r"(?<!\\)\\{4}([nr])")
# The share of the time allowed that must be left to begin the second reading,
# and the share kept back for answering the host.
_SECOND_READING_NEEDS = 0.25
_ANSWER_MARGIN = 0.1


def _line_break(escape: re.Match[str]) -> str:
    return _LINE_BREAKS.get(escape.group(1), escape.group(0))


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        return False
    return True


def _with_line_breaks(result: str) -> str:
    """The text to scan for ``result``, with a JSON document's line breaks made real.

    A host may hand a result over as a JSON document. A line break inside one
    of its strings is then the two characters backslash and ``n``, and a rule
    that asks whether things share a line sees the whole result as one line.
    Each such escape becomes a space and the line break, so the length and
    every other character stay as they were. Text that is not a JSON document
    comes back unchanged, because there a backslash is only a backslash. So
    does a result longer than the scan reads.
    """
    if len(result) > MAX_PARAM_TEXT_LEN or "\\" not in result:
        return result
    if _JSON_START.match(result) is None:
        return result
    if not _is_json(result):
        return result
    return _ESCAPE.sub(_line_break, result)


def _padded_break(escape: re.Match[str]) -> str:
    return _LINE_BREAKS[escape.group(1)].rjust(len(escape.group(0)))


def _string_line_breaks(found: re.Match[str]) -> str:
    body, end = found.groups()
    if "\\" not in body:
        return found.group(0)
    if _JSON_INSIDE.match(body):
        if _JSON_INSIDE_TWICE.search(body):
            body = _INNERMOST_BREAK.sub(_padded_break, body)
        body = _INNER_BREAK.sub(_padded_break, body)
    return '"' + _ESCAPE.sub(_line_break, body) + end


def _nested_line_breaks(result: str, first: str) -> str | None:
    """A second text to scan for ``result``, or ``None`` when ``first`` says it all.

    ``first`` is what ``_with_line_breaks`` gave. A string that holds another
    JSON document has its line breaks made real here too, up to three documents
    deep, and every other character keeps its place. A result longer than the
    scan reads is read by its shape, as far as the scan goes, so nothing after
    that point changes how the part before it is read.
    """
    covered = result[:MAX_PARAM_TEXT_LEN]
    if "\\" not in covered or _JSON_START.match(covered) is None:
        return None
    if len(result) <= MAX_PARAM_TEXT_LEN and (
        _ESCAPED_ESCAPE.search(result) is None or (first == result and not _is_json(result))
    ):
        return None
    second = _JSON_STRING.sub(_string_line_breaks, covered)
    return None if second == first[:MAX_PARAM_TEXT_LEN] else second


def _ingestion(tool_name: str) -> bool:
    return is_ingestion(tool_name, _NON_INGESTING)


def _budget(core: Core, timeout: float | None = None) -> float:
    engine = core.engine
    raw = _DEFAULT_TIMEOUT
    if engine is not None:
        raw = float(engine.config.scanners.timeout_seconds)
    if raw <= 0:
        raw = _DEFAULT_TIMEOUT
    budget = min(60.0, raw) + core.limits.result_margin_s
    return budget if timeout is None else min(budget, max(0.0, timeout))


def _skip(core: Core, tool: str, kind: str) -> None:
    canon = canonicalize_tool_name(tool)
    excluded = kind == "excluded" and canon in _NON_INGESTING
    if not core.book.note_ingest_skip(canon, kind, excluded):
        return
    if kind == "excluded":
        logger.debug("PETASOS_INGEST_EXCLUDED tool=%s canon=%s", tool, canon)
    else:
        logger.debug("PETASOS_INGEST_NOT_STRING tool=%s kind=%s", tool, kind)


def _cadence_key(call: ToolCall, session_id: str) -> str:
    host = call.host_session
    if isinstance(host, str) and host.strip():
        return host
    if call.session.strip():
        return call.session
    if call.agent is not None and session_id.strip():
        return session_id
    return "uncorrelated"


async def _ingest(
    core: Core,
    pipeline: Any,
    result: str,
    session_id: str | None,
    armed: bool,
    guard: Any,
    budget: float,
) -> Any:
    clock = asyncio.get_running_loop().time
    deadline = clock() + budget
    text = _with_line_breaks(result)
    lock = core.runtime.ingest_lock
    if lock is None:
        lock = asyncio.Lock()
    async with lock:
        scan = await asyncio.wait_for(
            scan_ingestion_result(
                pipeline,
                text,
                direction="inbound",
                session_id=session_id if armed else None,
                weight_cap=guard.scan_weight_cap if armed and guard is not None else 0.0,
                inspect_lock=core.runtime.inspect,
            ),
            timeout=max(0.0, deadline - clock()),
        )
        if deadline - clock() < budget * _SECOND_READING_NEEDS:
            return scan
        second = _nested_line_breaks(result, text)
        if second is None:
            return scan
        # This reading adds findings to the first and takes none away. If it runs
        # out of time or fails, the first stands as it is.
        try:
            more = await asyncio.wait_for(
                scan_text_again(pipeline, second, direction="inbound"),
                timeout=max(0.0, deadline - budget * _ANSWER_MARGIN - clock()),
            )
        except Exception as exc:
            logger.info(
                "PETASOS_INGEST_NESTED_UNREAD len=%d cause=%s", len(result), type(exc).__name__
            )
            return scan
    return with_more_findings(scan, more)


def transform(
    core: Core, call: ToolCall, result: object, *, timeout: float | None = None
) -> str | None:
    """Annotate an ingested result, or return ``None`` to leave it unchanged."""
    core.observe(announce=False)
    if not core.armed:
        return None
    if not isinstance(result, str) or not result:
        if _ingestion(call.tool):
            kind = "empty" if isinstance(result, str) else type(result).__name__
            _skip(core, call.tool, kind)
        return None
    if not _ingestion(call.tool):
        _skip(core, call.tool, "excluded")
        return None
    if core.phase is not Phase.READY or core.engine is None:
        return None

    session_id = core.book.session_id(call.session, call.agent)
    budget = _budget(core, timeout)
    engine = core.engine
    pipeline = engine.pipeline
    guard = engine.guard
    correlatable = bool(call.session) or call.agent is not None
    armed = guard is not None and correlatable
    scan = None
    cause: str | None = None
    uncorrelated = "no_guard" if guard is None else "uncorrelatable"
    if not armed and core.book.claim_uncorrelated(uncorrelated):
        logger.warning(
            "PETASOS_INGEST_UNCORRELATED tool=%s cause=%s "
            "-- ingestion scans will not accumulate; session backstop inert",
            call.tool,
            uncorrelated,
        )
    try:
        scan = core.runtime.run_ingest(
            _ingest(core, pipeline, result, session_id, armed, guard, budget),
            timeout=budget,
        )
    except (TimeoutError, concurrent.futures.TimeoutError):
        cause = "timeout"
    except Exception:
        cause = "raised"

    head = getattr(scan, "head", None) if scan is not None else None
    floor = None
    if head is not None:
        floor = next(
            (item for item in head.scanner_results if item.scanner_name == "minimal"),
            None,
        )
    findings = () if scan is None else scan.findings
    if cause is None:
        if scan is not None and getattr(scan, "inspect_failed", False):
            cause = "inspect_error"
        elif scan is None or head is None or not head.scanner_results or floor is None:
            cause = "boundary"
        elif floor.error is not None:
            cause = "floor_error"
        elif (
            not head.safe
            and engine.fail_mode() != "open"
            and any(item.error is not None for item in head.scanner_results)
        ):
            cause = "scanner_error"
        elif scan.errors:
            cause = "sweep_error"

    faults: tuple[ModelFault, ...] = ()
    if cause is not None:
        failed = (
            sorted({item.scanner_name for item in head.scanner_results if item.error is not None})
            if cause == "scanner_error" and head is not None
            else []
        )
        detail = f" scanners={','.join(failed)}" if failed else ""
        if cause == "scanner_error" and head is not None:
            faults = tuple(
                fault
                for fault in (fault_of(item) for item in head.scanner_results)
                if fault is not None
            )
        try:
            if core.book.ingest_unscanned.due(_cadence_key(call, session_id)):
                logger.warning(
                    "PETASOS_INGEST_UNSCANNED tool=%s session=%s cause=%s%s len=%d",
                    call.tool,
                    session_id,
                    cause,
                    detail,
                    len(result),
                )
                core.emit(
                    session_id=session_id,
                    tool=call.tool,
                    event_type="ingest_unscanned",
                    reason=f"{RESULT_SCAN_ERROR_REASON} cause={cause}{detail} len={len(result)}",
                )
        except Exception:
            logger.warning(
                "PETASOS_INGEST_UNSCANNED_CADENCE_ERROR tool=%s cause=%s",
                call.tool,
                cause,
            )
        # An optional failure is recorded even when a finding already supplies
        # the more useful warning. Preserve that finding's existing annotation.
        if cause != "scanner_error" or not any(
            blocks(item.severity) and item.finding_type != "pii" for item in findings
        ):
            return annotate_ingestion(
                call.tool,
                result,
                findings,
                cause=cause,
                regime=None,
                scanned_chars=0,
                total_chars=0,
                session_id=session_id,
                score=0.0,
                tier="none",
                logger=logger,
                emit=core.emit,
                faults=faults,
                retry_command=core.host.retry_command,
            )

    if scan is None:
        return None
    coverage = scan.coverage
    raw = head.session_score if head is not None else None
    exact = float(raw) if raw is not None else 0.0
    return annotate_ingestion(
        call.tool,
        result,
        findings,
        cause=None,
        regime=coverage.regime,
        scanned_chars=coverage.scanned_chars,
        total_chars=coverage.total_chars,
        session_id=session_id,
        # The score decays with the clock; one decimal is what a reader needs
        # and keeps the recorded value stable between nearby readings.
        score=round(exact, 1),
        tier=evaluate_tier(exact, engine.config),
        logger=logger,
        emit=core.emit,
        # A finding supplies the banner, but the scanner still needs repair.
        faults=faults,
        retry_command=core.host.retry_command,
    )


def finished(core: Core, call: ToolCall, result: str, duration_ms: int) -> None:
    """Record taint for a completed call. A missing pipeline does nothing."""
    if core.phase is not Phase.READY or core.engine is None:
        return
    core.observe(announce=False)
    if not core.armed:
        return
    logger.debug("PETASOS_TOOL_COMPLETE tool=%s duration_ms=%d", call.tool, duration_ms)
    engine = core.engine
    if engine is None or not engine.namespaces:
        return
    try:
        source = match_source_namespace(call.tool, engine.namespaces)
        if source is None:
            return
        if not call.session and call.agent is None:
            return
        engine.taint.capture(
            core.book.session_id(call.session, call.agent),
            result,
            source,
        )
    except Exception as exc:
        logger.debug("Petasos taint capture failed: %s; skipping", exc)
