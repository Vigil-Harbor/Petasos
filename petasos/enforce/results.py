"""Tool results and the bookkeeping after a call finishes.

A result scan never withholds the text. An incomplete scan adds an unverified
notice under the live failure policy. Taint is recorded only for a finished
call that has a stable session.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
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
from petasos.pipeline.findings import is_credential
from petasos.pipeline.ingest import scan_ingestion_result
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
_SPACE = re.compile(r"\s*")
# A line that can be JSON with an escape in it. The other lines cost no parse.
_LINE = re.compile(r'(?<![^\r\n])[^\S\r\n]*[{\["][^\r\n]*')
_JSON = json.JSONDecoder()
# One escape, or a run of the ``\uXXXX`` kind, whose surrogates belong in pairs. An
# escaped backslash is taken first, so the ``u0001`` after it stays plain text.
_ESCAPE = re.compile(r"\\(u[0-9A-Fa-f]{4}(?:\\u[0-9A-Fa-f]{4})*|.)", re.DOTALL)
_WRITTEN_SHORT = {"n": " \n", "r": " \r", "t": " \t", "b": "\b", "f": "\f", "/": "/"}
_STRING = re.compile(r'"(?:[^"\\]++|\\.)*+"', re.DOTALL)
# A result that is JSON, a string in it that is JSON again, and one more inside that.
_MOST_DOCUMENTS = 3


def _unescape(escape: re.Match[str]) -> str:
    code = escape.group(1)
    if len(code) == 1:
        return _WRITTEN_SHORT.get(code, escape.group(0))
    text = str(json.loads(f'"{escape.group(0)}"')).encode("utf-8", "replace").decode()
    return _quoted(text)


def _quoted(text: str) -> str:
    """``text`` with the two characters escaped that would end a string."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _json_end(text: str) -> int:
    """Where the JSON at the start of ``text`` ends: one document, or several."""
    end = 0
    while start := _SPACE.match(text, end):
        try:
            _, end = _JSON.raw_decode(text, start.end())
        except (ValueError, RecursionError):
            break
    return end


def _json_parts(text: str) -> list[tuple[int, int]]:
    """Where ``text`` is JSON that holds an escape: at its start, and in later lines.

    The JSON at the start may run over many lines. After it, each line is judged by
    itself and counts when all of it is JSON, whatever the lines around it are.
    """
    end = _json_end(text)
    parts = [(0, end)] if "\\" in text[:end] else []
    for line in _LINE.finditer(text, end):
        written = line.group()
        if "\\" in written and not written[_json_end(written) :].strip():
            parts.append(line.span())
    return parts


def _unescaped(text: str, parts: list[tuple[int, int]], most: int) -> tuple[str, bool]:
    """``text`` with the escapes in ``parts``, which are JSON, made real.

    A string that holds such parts itself is read the same way, ``most`` deep. The
    second value says whether that reached every escape.
    """
    whole = True

    def read(string: re.Match[str]) -> str:
        nonlocal whole
        written = string.group()
        if "\\" not in written:
            return written
        held = str(json.loads(written)).encode("utf-8", "replace").decode()
        if "\\" in held and (inside := _json_parts(held)):
            if most > 1:
                inner, reached = _unescaped(held, inside, most - 1)
                whole = whole and reached
                return f'"{_quoted(inner)}"'
            whole = False
        return _ESCAPE.sub(_unescape, written)

    done: list[str] = []
    last = 0
    for start, end in parts:
        done += text[last:start], _STRING.sub(read, text[start:end])
        last = end
    return "".join(done) + text[last:], whole


def _with_line_breaks(result: str) -> tuple[str, bool]:
    r"""The text to scan for ``result``, with the escapes of its JSON made real.

    A host may hand a result over as a JSON document, or as JSON Lines, where a line
    that is not JSON can stand anywhere. Another plugin can add its own text after
    that. A line break inside a JSON string is then the two characters backslash and
    ``n``, and a rule that asks whether things share a line sees them all on one line.
    Each such escape becomes a space and the line break, and so does a tab. A
    ``\uXXXX`` becomes the one character it stands for, as do ``\b`` and ``\f``, so
    a hidden character is found as in the raw text. The text gets shorter by that:
    a position counts the characters of the text that is returned here. An escaped
    quote or backslash stays escaped, so strings end where they did. What is not JSON
    comes back unchanged, because there a backslash is only a backslash. So does a
    result longer than the scan reads.

    The second value is false when JSON was nested in strings of JSON too deep to
    read, so that something hidden there may have been missed.
    """
    if len(result) > MAX_PARAM_TEXT_LEN or "\\" not in result:
        return result, True
    return _unescaped(result, _json_parts(result), _MOST_DOCUMENTS)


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
    text: str,
    session_id: str | None,
    armed: bool,
    guard: Any,
    budget: float,
) -> Any:
    lock = core.runtime.ingest_lock
    if lock is None:
        lock = asyncio.Lock()
    async with lock:
        return await asyncio.wait_for(
            scan_ingestion_result(
                pipeline,
                text,
                direction="inbound",
                session_id=session_id if armed else None,
                weight_cap=guard.scan_weight_cap if armed and guard is not None else 0.0,
                inspect_lock=core.runtime.inspect,
            ),
            timeout=budget,
        )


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
    reached = True
    try:
        text, reached = _with_line_breaks(result)
        scan = core.runtime.run_ingest(
            _ingest(core, pipeline, text, session_id, armed, guard, budget),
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
    frequency = engine.config.frequency

    def count_notice() -> int:
        if not armed:
            return 0
        return core.book.notices.add(
            session_id,
            hashlib.sha256(result.encode(errors="replace")).hexdigest(),
            limit=frequency.rolling_threshold,
            window_s=frequency.rolling_window_seconds,
        )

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
        elif not reached:
            cause = "nested_too_deep"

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
        # Such a failure is recorded even when a finding already supplies the
        # more useful warning. Preserve that finding's existing annotation.
        if cause not in ("scanner_error", "nested_too_deep") or not any(
            blocks(item.severity) and item.finding_type != "pii" and not is_credential(item)
            for item in findings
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
                count_notice=count_notice,
                window_s=frequency.rolling_window_seconds,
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
        count_notice=count_notice,
        window_s=frequency.rolling_window_seconds,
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
