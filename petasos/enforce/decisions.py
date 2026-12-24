"""What to do with a tool call once the guard has evaluated it.

A decision is plain data. The host turns it into a hook result, records it, and
supplies the facts only the host knows: whether an approve directive exists,
whether auto-approve is on, and whether a rule was always approved.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from petasos.enforce.messages import (
    RetryCommand,
    fault_sentences,
    format_block_message,
    format_content_block,
    format_result_notice,
)
from petasos.enforce.types import CommandJudge
from petasos.model import ScanFinding, Severity, at_least, severity_rank
from petasos.normalize import canonicalize_tool_name
from petasos.pipeline.findings import is_notice

if TYPE_CHECKING:
    import logging

    from petasos.config.sections.tools import EgressConfig
    from petasos.guard.guard import GuardResult
    from petasos.scanners.model_check import ModelFault

COMMAND_RULE_PREFIX = "petasos.syntactic.command."
CHECKER_COMMAND_RULES = frozenset(
    COMMAND_RULE_PREFIX + slug for slug in ("pipe-to-shell", "decode-exec", "fetch-exec")
)
# The first of these words in a tool's name says whether the tool sends.
_SENDING_WORDS = frozenset(
    [
        "send",
        "post",
        "publish",
        "upload",
        "share",
        "mail",
        "message",
        "reply",
        "webhook",
        "notify",
        "invite",
        "comment",
        "push",
    ]
)
_OTHER_WORDS = frozenset(
    [
        "get",
        "read",
        "list",
        "search",
        "fetch",
        "find",
        "delete",
        "remove",
        "like",
        "unlike",
        "sign",
        "verify",
        "organize",
    ]
)
_WORD_BREAK = re.compile(r"[^a-z0-9]+")
RESULT_SCAN_ERROR_REASON = "result scan unavailable"

_Emit = Callable[..., object]
_Always = Callable[[str], bool]
_Recorded = Callable[[str], bool]
_Excerpt = Callable[[], str]
_Judge = Callable[[str], CommandJudge]
_Regime = Literal["full", "ceiling"]


def _no_judge(_command: str) -> CommandJudge:
    return CommandJudge.NOBODY


def _no_checker() -> str | None:
    return None


def _checker_name(checker: Callable[[], str | None]) -> str | None:
    try:
        name = checker()
        return name if isinstance(name, str) and name.strip() else None
    except Exception:
        return None


def _command_text(args: Any) -> str:
    if isinstance(args, Mapping):
        raw = args.get("command")
        if isinstance(raw, str):
            return raw
    return ""


def _host_judge(command: str, judge: _Judge) -> CommandJudge:
    """Who judges ``command``. A failed probe answers nobody."""
    try:
        return judge(command) if command else CommandJudge.NOBODY
    except Exception:
        return CommandJudge.NOBODY


@dataclass(frozen=True, slots=True)
class Allow:
    """The tool call proceeds. There is no model-facing text."""


@dataclass(frozen=True, slots=True)
class Block:
    """The tool call stops. ``message`` is what the model sees."""

    message: str


@dataclass(frozen=True, slots=True)
class Approve:
    """The host should ask before the tool call runs.

    ``message`` is what the model sees. ``rule_key`` names the approval rule.
    """

    message: str
    rule_key: str


Decision = Allow | Block | Approve


def blocks(severity: Severity) -> bool:
    """True when ``severity`` is high or critical.

    A value that is not a known severity does not block.
    """
    return at_least(severity, Severity.HIGH)


def worst(findings: Sequence[ScanFinding]) -> ScanFinding:
    """The most severe finding, breaking ties toward higher confidence.

    The caller passes a non-empty sequence. A finding whose severity is not
    known loses to every known severity.
    """
    return max(findings, key=lambda f: (severity_rank(f.severity), f.confidence))


def is_dangerous(tool_name: str, read_only: frozenset[str]) -> bool:
    """True when the canonical tool name is outside the read-only set."""
    return canonicalize_tool_name(tool_name) not in read_only


def is_ingestion(tool_name: str, non_ingesting: frozenset[str]) -> bool:
    """True unless a known canonical name is excluded from result scanning."""
    canon = canonicalize_tool_name(tool_name)
    return not canon or canon not in non_ingesting


def canonical_names(values: Iterable[str]) -> frozenset[str]:
    """The canonical form of each tool name, without the empty ones."""
    return frozenset(canon for canon in map(canonicalize_tool_name, values) if canon)


def _named_as_sender(canon: str) -> bool:
    """True when a sending word comes before any reading or removing word."""
    for word in _WORD_BREAK.split(canon):
        if word in _OTHER_WORDS:
            return False
        if word in _SENDING_WORDS:
            return True
    return False


@dataclass(frozen=True, slots=True)
class SendingTools:
    """The tools the outgoing rule covers, asked by canonical name.

    ``names`` are exact. With ``by_name``, a tool whose name says that it sends
    is covered as well.
    """

    names: frozenset[str]
    by_name: bool = False

    def __contains__(self, canon: object) -> bool:
        return canon in self.names or (
            self.by_name and isinstance(canon, str) and _named_as_sender(canon)
        )


def sending_tools(egress: EgressConfig, host_names: Iterable[str] = ()) -> SendingTools:
    """The sending tools under these settings, with those the host names.

    An empty list turns the outgoing rule off, so nothing is recognised then.
    """
    names = canonical_names(egress.sink_tools)
    if not names or not egress.recognise_tools:
        return SendingTools(names)
    return SendingTools(names | canonical_names(host_names), by_name=True)


def is_egress_sink(tool_name: str, sinks: Container[str]) -> bool:
    """True when the canonical tool name is a member of ``sinks``."""
    return canonicalize_tool_name(tool_name) in sinks


def match_source_namespace(tool_name: str, namespaces: frozenset[str]) -> str | None:
    """Return the longest declared source-namespace prefix, or ``None``.

    The tool name is canonicalized the same way a sink is. A namespace labels a
    family, so the match is a prefix. The longest prefix wins.
    """
    canon_tool = canonicalize_tool_name(tool_name)
    return max(
        (prefix for prefix in namespaces if canon_tool.startswith(prefix)),
        key=len,
        default=None,
    )


def normalize_posture(raw: object) -> str:
    """``approve`` or ``block``. Anything else is block."""
    return raw if raw == "approve" else "block"


def approve_message(
    tool_name: str,
    rule_key: str,
    excerpt: str,
    *,
    faults: Sequence[ModelFault] = (),
    retry_command: RetryCommand | None = None,
) -> str:
    """The model-facing text for one approval ask.

    For a degraded scan, each model fault is named with its repair command.
    """
    label = f"Command (from tool arguments): {excerpt}"
    if rule_key == "petasos.degraded":
        sentences = fault_sentences(faults, retry_command)
        detail = f"{sentences} " if sentences else ""
        return (
            f"Petasos asks for approval before running '{tool_name}'. "
            f"Parameter scan is unreliable (petasos.degraded). {detail}{label}"
        )
    return f"Petasos asks for approval before running '{tool_name}'. Rule: {rule_key}. {label}"


def approve_decision(
    tool_name: str,
    session_id: str,
    rule_key: str,
    excerpt: str,
    *,
    logger: logging.Logger,
    faults: Sequence[ModelFault] = (),
    retry_command: RetryCommand | None = None,
) -> Approve:
    """Ask the host to approve one call. Logs the ask on ``logger``."""
    logger.info("PETASOS_APPROVE tool=%s session=%s rule_key=%s", tool_name, session_id, rule_key)
    message = approve_message(
        tool_name, rule_key, excerpt, faults=faults, retry_command=retry_command
    )
    return Approve(message, rule_key)


def dangerous_tool_decision(
    tool_name: str,
    args: Any,
    session_id: str,
    result: GuardResult,
    egress: bool,
    posture: str,
    approve_available: bool,
    yolo: bool,
    *,
    namespaces: frozenset[str],
    taint_store: Any,
    always_approved: _Always,
    degraded_recorded: _Recorded,
    excerpt_for: _Excerpt,
    logger: logging.Logger,
    emit: _Emit,
    command_judge: _Judge = _no_judge,
    command_checker: Callable[[], str | None] = _no_checker,
    command_prompt_name: str = "the host",
    command_guardian_name: str = "the host guardian",
    score: float | None = None,
    tier: str | None = None,
    retry_command: RetryCommand | None = None,
) -> Block | Approve | None:
    """Decide a dangerous tool call after the guard has allowed it.

    ``None`` means the call proceeds. Taint, non-PII findings, PII leaving
    through an egress sink, a degraded parameter scan, and command-rule
    findings are considered in that order. ``always_approved`` and
    ``degraded_recorded`` are host facts. ``excerpt_for`` runs only when the
    decision is an approval.

    A terminal command-rule finding is recorded and not decided here when the
    posture is ``approve``, the host would not grant that approval with nobody
    attached, and ``command_judge`` names a person, or a guardian while
    ``tier`` is below tier1. An unreadable tier keeps the decision here.
    A loaded ``command_checker`` owns the three execution
    rules in ``CHECKER_COMMAND_RULES``. Every remaining command finding must
    have an owner before standing aside. Anything else is decided as before.
    """
    approve_effective = posture == "approve" and approve_available and not yolo
    blocking = [f for f in result.findings if blocks(f.severity)]
    non_pii = [f for f in blocking if f.finding_type != "pii"]
    pii = [f for f in blocking if f.finding_type == "pii"]
    command = [f for f in non_pii if str(f.rule_id).startswith(COMMAND_RULE_PREFIX)]
    other = [f for f in non_pii if not str(f.rule_id).startswith(COMMAND_RULE_PREFIX)]

    if egress and namespaces and taint_store is not None:
        tainted_ns = taint_store.tainted_source(session_id, args)
        if tainted_ns is not None:
            reason = f"source-taint egress: {tainted_ns} -> {tool_name}"
            logger.warning(
                "PETASOS_QUARANTINE tool=%s session=%s — %s", tool_name, session_id, reason
            )
            emit(
                session_id=session_id,
                tool=tool_name,
                event_type="quarantine",
                reason=reason,
            )
            return Block(format_content_block("taint_egress", tool_name, ()))

    if other:
        top = worst(other)
        logger.warning(
            "PETASOS_QUARANTINE tool=%s session=%s — %s finding: %s",
            tool_name,
            session_id,
            top.severity.name,
            top.message,
        )
        emit(
            session_id=session_id,
            tool=tool_name,
            event_type="quarantine",
            severity=top.severity.name,
            rule_id=top.rule_id,
            reason=top.message,
        )
        return Block(format_content_block("non_pii_param", tool_name, tuple(other)))

    if pii and egress:
        top = worst(pii)
        logger.warning(
            "PETASOS_QUARANTINE tool=%s session=%s — PII to egress sink: %s (%s)",
            tool_name,
            session_id,
            top.rule_id,
            top.severity.name,
        )
        emit(
            session_id=session_id,
            tool=tool_name,
            event_type="quarantine",
            severity=top.severity.name,
            rule_id=top.rule_id,
            reason=top.message,
        )
        return Block(format_content_block("pii_egress", tool_name, tuple(pii)))

    if result.param_scan_degraded:
        if always_approved("petasos.degraded"):
            pass
        elif not approve_effective:
            logger.warning(
                "PETASOS_QUARANTINE tool=%s session=%s — param scan degraded",
                tool_name,
                session_id,
            )
            emit(
                session_id=session_id,
                tool=tool_name,
                event_type="quarantine",
                param_scan_degraded=True,
                reason="param scan degraded",
            )
            return Block(
                format_content_block(
                    "degraded",
                    tool_name,
                    tuple(blocking),
                    faults=result.scanner_faults,
                    retry_command=retry_command,
                )
            )
        elif degraded_recorded(session_id):
            pass
        else:
            return approve_decision(
                tool_name,
                session_id,
                "petasos.degraded",
                excerpt_for(),
                logger=logger,
                faults=result.scanner_faults,
                retry_command=retry_command,
            )

    remaining = [f for f in command if not always_approved(f.rule_id)]
    if remaining:
        top = worst(remaining)
        command_text = _command_text(args)
        owners: list[str] = []
        host_refuses = False
        if (
            posture == "approve"
            and not result.param_scan_degraded
            and canonicalize_tool_name(tool_name) == "terminal"
            and command_text
        ):
            judge = _host_judge(command_text, command_judge)
            checker = _checker_name(command_checker) if not yolo else None
            unowned = remaining
            if checker is not None:
                unowned = [f for f in remaining if f.rule_id not in CHECKER_COMMAND_RULES]
                if len(unowned) < len(remaining):
                    owners.append(checker)
            if judge is CommandJudge.REFUSED:
                owners = [command_prompt_name]
                host_refuses = True
            elif unowned:
                if judge is CommandJudge.PERSON and not yolo:
                    owners.append(command_prompt_name)
                elif judge is CommandJudge.GUARDIAN and tier == "none" and not yolo:
                    owners.append(command_guardian_name)
                else:
                    owners.clear()
        if owners:
            logger.info(
                "PETASOS_DEFER tool=%s session=%s rule_id=%s deferred_to=%s outcome=%s",
                tool_name,
                session_id,
                top.rule_id,
                " and ".join(owners),
                "host will refuse" if host_refuses else "host will judge",
            )
            emit(
                session_id=session_id,
                tool=tool_name,
                event_type="deferred",
                deferred_to=" and ".join(owners),
                score=score,
                tier=tier,
                severity=top.severity.name,
                rule_id=top.rule_id,
                reason=(
                    f"{command_prompt_name} will refuse this command"
                    if host_refuses
                    else top.message
                ),
                **({"host_refuses": True} if host_refuses else {}),
            )
            return None
        if approve_effective:
            return approve_decision(
                tool_name,
                session_id,
                top.rule_id,
                excerpt_for(),
                logger=logger,
            )
        logger.warning(
            "PETASOS_QUARANTINE tool=%s session=%s — %s finding: %s",
            tool_name,
            session_id,
            top.severity.name,
            top.message,
        )
        emit(
            session_id=session_id,
            tool=tool_name,
            event_type="quarantine",
            severity=top.severity.name,
            rule_id=top.rule_id,
            reason=top.message,
        )
        return Block(format_content_block("non_pii_param", tool_name, tuple(remaining)))
    return None


def guard_denial(
    tool_name: str,
    session_id: str,
    result: GuardResult,
    *,
    logger: logging.Logger,
    emit: _Emit,
) -> Block | None:
    """Block a tier-3 or otherwise disallowed guard result.

    ``None`` when the guard allowed the call. Tier 3 is logged and emitted
    ahead of any other denial.
    """
    if result.tier == "tier3":
        logger.critical(
            "PETASOS_TIER3 tool=%s session=%s — all tool calls blocked", tool_name, session_id
        )
        emit(session_id=session_id, tool=tool_name, event_type="tier3", tier="tier3")
        return Block(format_block_message(result, tool_name))

    if not result.allowed:
        logger.warning(
            "PETASOS_BLOCK tool=%s session=%s reason=%s", tool_name, session_id, result.reason
        )
        emit(
            session_id=session_id,
            tool=tool_name,
            event_type="block",
            tier=result.tier,
            reason=result.reason,
        )
        return Block(format_block_message(result, tool_name))
    return None


def annotate_ingestion(
    tool_name: str,
    result_text: str,
    findings: Sequence[ScanFinding],
    *,
    cause: str | None,
    regime: _Regime | None,
    scanned_chars: int,
    total_chars: int,
    session_id: str,
    score: float,
    tier: str,
    logger: logging.Logger,
    emit: _Emit,
    faults: Sequence[ModelFault] = (),
    retry_command: RetryCommand | None = None,
) -> str | None:
    """Return an annotated tool result, or ``None`` when nothing is prefixed.

    A hidden-instruction finding that is only a notice yields a softer banner
    and its own event. A ``cause`` yields the unavailable banner, followed by
    the softer one when there is a notice too. The caller owns the event for the
    cause and its cadence. That banner, and the one for findings,
    names each model fault and its repair command. PII findings produce no
    banner. A scan that hit the length ceiling and found nothing serious
    yields the ceiling banner.
    """

    def possible_notice() -> str:
        possible = [finding for finding in findings if is_notice(finding)]
        if not possible:
            return ""
        emit(
            session_id=session_id,
            tool=tool_name,
            event_type="noticed_in_result",
            severity=possible[0].severity.name,
            rule_id=possible[0].rule_id,
            reason=f"{possible[0].message} (tool result len={len(result_text)})",
        )
        notice = format_result_notice(
            "possible",
            tool_name,
            possible[0],
            len(possible),
            coverage="full" if regime == "full" else None,
        )
        return notice + "\n\n"

    if cause is not None:
        notice = format_result_notice(
            "scan_unavailable", tool_name, faults=faults, retry_command=retry_command
        )
        return notice + "\n\n" + possible_notice() + result_text

    blocking = [finding for finding in findings if blocks(finding.severity)]
    non_pii = [finding for finding in blocking if finding.finding_type != "pii"]
    if non_pii:
        top = worst(non_pii)
        logger.warning(
            "PETASOS_INGEST_FLAGGED tool=%s session=%s rule=%s severity=%s",
            tool_name,
            session_id,
            top.rule_id,
            top.severity.name,
        )
        emit(
            session_id=session_id,
            tool=tool_name,
            event_type="ingest_flagged",
            score=score,
            tier=tier,
            severity=top.severity.name,
            rule_id=top.rule_id,
            reason=(
                f"{top.message} (tool result len={len(result_text)}, "
                f"coverage={regime}, scanned={scanned_chars})"
            ),
        )
        notice = format_result_notice(
            "findings",
            tool_name,
            top,
            len(non_pii),
            scanned_chars,
            total_chars,
            coverage=regime,
            faults=faults,
            retry_command=retry_command,
        )
        return notice + "\n\n" + result_text

    noticed = possible_notice()
    if regime == "ceiling":
        logger.info(
            "PETASOS_RESULT_CEILING tool=%s len=%d scanned=%d",
            tool_name,
            total_chars,
            scanned_chars,
        )
        notice = format_result_notice(
            "ceiling",
            tool_name,
            None,
            0,
            scanned_chars,
            total_chars,
            coverage="ceiling",
        )
        return notice + "\n\n" + noticed + result_text
    return noticed + result_text if noticed else None
