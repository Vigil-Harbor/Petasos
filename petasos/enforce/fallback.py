"""The syntactic-only gate used before the pipeline is ready, and after it fails.

The gate scans dangerous-tool parameters with one scanner. The decision under
each fail mode is separate: only ``open`` can allow a dangerous call, and only
when that scan came back clean.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from petasos.config.floors import INJECTION_PREFIX
from petasos.enforce.decisions import Block, blocks, worst
from petasos.enforce.messages import format_block_message, format_content_block
from petasos.guard.bounds import start_step
from petasos.guard.guard import GuardResult
from petasos.guard.params import PARAM_SCAN_DIRECTION, render_param_text
from petasos.guard.uploads import _upload_texts, upload_finding
from petasos.normalize import canonicalize_tool_name
from petasos.pipeline.findings import apply_rules, is_credential, is_notice, suppressed_matches

if TYPE_CHECKING:
    import logging

    from petasos.config.sections import RulesConfig
    from petasos.enforce.messages import ContentBlockPath, TimedOut
    from petasos.model import ScanFinding, SuppressedMatch

_Emit = Callable[..., object]
_Run = Callable[[Any], Any]
_Dangerous = Callable[[str], bool]


@dataclass(frozen=True, slots=True)
class FallbackScan:
    """What the syntactic gate did.

    ``outcome`` is ``skipped``, ``clean``, ``errored``, ``late`` or ``blocked``.
    ``late`` is a scan that ``run`` gave up on.
    ``block`` is set only for ``blocked``. ``credentials`` are the rules that
    matched a credential in a call this scan did not block, and ``notices`` those that
    matched hidden-instruction wording which the rule settings let pass. ``whole`` says
    that all of the call was read, and not only the part up to the cap on its length.
    ``uploads`` says that a command in it sends a key or credential file.
    """

    outcome: str
    block: Block | None
    credentials: tuple[str, ...] = ()
    notices: tuple[str, ...] = ()
    whole: bool = False
    uploads: bool = False


async def _read_upload(
    tool_name: str,
    args: Mapping[str, Any],
    folder: Callable[[], str | None] | None,
) -> tuple[ScanFinding, ...]:
    """The finding for a command that sends a credential file. Read before the text, so
    a scan that breaks does not hide it."""
    tool = canonicalize_tool_name(tool_name)
    if not _upload_texts(tool, args):
        return ()
    starts_in = folder() if folder is not None else None
    start_step()
    # A folder the host could not tell stays unknown, as the ready guard reads
    # it: a name that is a credential by itself is still found.
    found = upload_finding(tool, args, starts_in)
    return () if found is None else (found,)


def let_pass(
    suppressed: Sequence[SuppressedMatch], findings: Sequence[ScanFinding]
) -> tuple[str, ...]:
    """The hidden-instruction rules that matched and that the settings keep from blocking."""
    return (
        *(
            match.rule_id
            for match in suppressed
            if match.setting == "rules.suppress" and match.rule_id.startswith(INJECTION_PREFIX)
        ),
        *(f.rule_id for f in findings if is_notice(f) and not is_credential(f)),
    )


def scan_fallback(
    tool_name: str,
    args: Mapping[str, Any],
    *,
    is_dangerous: _Dangerous,
    session_id_for: Callable[[], str],
    scanner_for: Callable[[], Any],
    rules: RulesConfig | None = None,
    run: _Run,
    logger: logging.Logger,
    emit: _Emit,
    is_sending: Callable[[str], bool] = lambda _tool: False,
    folder: Callable[[], str | None] | None = None,
) -> FallbackScan:
    """Scan the parameters of a tool that acts or sends, or skip any other.

    A credential stops a tool ``is_sending`` names, at any severity, and no other
    tool, as it does once the pipeline is up. A sending tool that only reads is
    stopped for what would leave through it and for nothing else.

    ``rules`` decides about each finding as it does once the pipeline is up.
    ``None`` is for settings that cannot be read: every rule is then on.
    ``is_dangerous`` is called outside the scan's own error boundary, so an
    unclassifiable name propagates. A scan that raises, or a scan result that
    carries an error and no blocking finding, is ``errored`` and returns no
    block. A blocking finding returns ``blocked`` and has already been logged
    and emitted.
    """
    dangerous = is_dangerous(tool_name)
    credentials: tuple[ScanFinding, ...] = ()
    notices: tuple[str, ...] = ()
    sent: tuple[ScanFinding, ...] = ()
    try:
        sending = is_sending(tool_name)
        if not dangerous and not sending:
            return FallbackScan("skipped", None)
        session_id = session_id_for()
        scanner = scanner_for()
        rendered = render_param_text(args)
        if rendered.truncated:
            logger.warning(
                "PETASOS_PARAM_TRUNCATED tool=%s session=%s len=%d scanned=%d",
                tool_name,
                session_id,
                rendered.original_len,
                len(rendered.text),
            )
        if not rendered.text:
            return FallbackScan("clean", None, whole=True)
        if dangerous:
            sent = run(lambda: _read_upload(tool_name, args, folder))
            if sent and rules is not None:
                sent = apply_rules(rules, sent, PARAM_SCAN_DIRECTION)
        result = run(lambda: scanner.scan(rendered.text, direction=PARAM_SCAN_DIRECTION))
        findings = result.findings
        suppressed: tuple[SuppressedMatch, ...] = ()
        if rules is not None:
            suppressed = suppressed_matches((result,), rules, PARAM_SCAN_DIRECTION)
            findings = apply_rules(rules, findings, PARAM_SCAN_DIRECTION)
        findings += sent
        credentials = tuple(f for f in findings if is_credential(f))
        # What a tool that only reads was given is a query, not the agent's own text.
        notices = let_pass(suppressed, findings) if dangerous else ()
        found = tuple(
            f for f in findings if not is_credential(f) and (dangerous or f.finding_type == "pii")
        )
        path: ContentBlockPath = "init"
        if not any(blocks(f.severity) for f in found):
            found, path = (credentials if sending else ()), "credential_egress"
        if found:
            top = worst(found)
            logger.warning(
                "PETASOS_FALLBACK_BLOCK tool=%s - syntactic fallback, scan found: %s",
                tool_name,
                top.rule_id,
            )
            emit(
                session_id=session_id,
                tool=tool_name,
                event_type="quarantine",
                severity=top.severity.name,
                rule_id=top.rule_id,
                reason=top.message,
            )
            return FallbackScan("blocked", Block(format_content_block(path, tool_name, found)))
        if result.error is not None:
            logger.warning(
                "PETASOS_FALLBACK_SCAN_ERROR tool=%s error=%r",
                tool_name,
                result.error,
            )
            named = tuple(f.rule_id for f in credentials)
            return FallbackScan("errored", None, named, notices, uploads=bool(sent))
    except TimeoutError:
        logger.warning("PETASOS_FALLBACK_SCAN_ERROR tool=%s error='out of time'", tool_name)
        return FallbackScan("late", None)
    except Exception as exc:
        logger.warning(
            "PETASOS_FALLBACK_SCAN_ERROR tool=%s error=%r",
            tool_name,
            str(exc),
        )
        return FallbackScan("errored", None, uploads=bool(sent))
    named = tuple(f.rule_id for f in credentials)
    whole = not rendered.truncated
    return FallbackScan("clean", None, named, notices, whole=whole, uploads=bool(sent))


def fallback_decision(
    tool_name: str,
    outcome: str | None,
    *,
    session_id: str,
    log_cause: str,
    block_reason: str,
    fail_mode: object,
    is_dangerous: _Dangerous,
    logger: logging.Logger,
    emit: _Emit,
) -> Block | None:
    """Block a dangerous call the syntactic gate did not already block.

    Only ``fail_mode == "open"`` can allow one, and only when ``outcome`` is
    ``clean``. Any other fail mode, including a missing or unrecognized value,
    blocks. An unclassifiable tool name is treated as dangerous. A read-only
    tool is allowed before the outcome is read. ``None`` means allow; for a tool
    that sends, ``calls.only_checked`` has the last word.
    """
    message: ContentBlockPath = "degraded"
    if outcome in ("out_of_time", "busy"):
        message = cast("TimedOut", outcome)
    try:
        dangerous = is_dangerous(tool_name)
    except Exception:
        dangerous = True  # an unclassifiable name fails secure, it does not raise
    if not dangerous:
        return None
    if outcome == "clean" and fail_mode == "open":
        return None
    logger.warning(
        "PETASOS_QUARANTINE tool=%s session=%s - %s, scan outcome=%s",
        tool_name,
        session_id,
        log_cause,
        "errored"
        if message != "degraded"
        else (outcome if outcome in ("clean", "errored") else "unreadable"),
    )
    emit(
        session_id=session_id,
        tool=tool_name,
        event_type="quarantine",
        param_scan_degraded=True,
        reason=block_reason,
    )
    return Block(format_content_block(message, tool_name, ()))


def tier3_unavailable_block(
    tool_name: str,
    session_id: str,
    *,
    logger: logging.Logger,
    emit: _Emit,
    ways_on: str = "",
) -> Block:
    """Block every tool when a failed evaluation finds a terminated session."""
    logger.critical(
        "PETASOS_TIER3 tool=%s session=%s - all tool calls blocked", tool_name, session_id
    )
    emit(session_id=session_id, tool=tool_name, event_type="tier3", tier="tier3")
    message = format_block_message(
        GuardResult(
            allowed=False,
            reason="session terminated (tier3)",
            findings=(),
            tier="tier3",
            param_scan_unsafe=False,
        ),
        tool_name,
    )
    return Block(message + ways_on)
