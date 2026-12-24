"""What to do with a tool call once the guard has evaluated it.

A decision is plain data. The host turns it into a hook result, records it, and
supplies the facts only the host knows: whether an approve directive exists,
whether auto-approve is on, and whether a rule was always approved.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from petasos.enforce.messages import (
    RetryCommand,
    failure_sentences,
    format_block_message,
    format_content_block,
    format_result_notice,
    many_notices_sentence,
)
from petasos.enforce.sending import name_was_shortened
from petasos.enforce.timed_host import HostLate
from petasos.enforce.types import CommandJudge
from petasos.guard.uploads import RULE_ID as UPLOAD_RULE
from petasos.model import ScanFinding, Severity, at_least, severity_rank
from petasos.normalize import canonicalize_tool_name
from petasos.pipeline.findings import is_credential, is_notice

if TYPE_CHECKING:
    import logging

    from petasos.guard.guard import GuardResult
    from petasos.scanners.model_check import ModelFault

COMMAND_RULE_PREFIX = "petasos.syntactic.command."
CHECKER_COMMAND_RULES = frozenset(
    COMMAND_RULE_PREFIX + slug for slug in ("pipe-to-shell", "decode-exec", "fetch-exec")
)
RESULT_SCAN_ERROR_REASON = "result scan unavailable"

_Emit = Callable[..., object]
_Always = Callable[[str], bool]
_Recorded = Callable[[str], bool]
_Excerpt = Callable[[], str]
_Judge = Callable[[str], CommandJudge]
_Regime = Literal["full", "ceiling"]

ANOTHER_PLUGIN = "another plugin"
A_SHELL_HOOK = "a shell hook in Hermes's settings"
# The agent reads who was ahead. A folder can have any name, a sentence too.
_PLAIN_PLUGIN = re.compile(r"the plugin '[A-Za-z0-9._-]{1,64}'")
ONE_CALL = "An answer here covers this one call, also when it is given for the session."


def not_shown(ahead: str) -> str:
    """Why a call was refused when ``ahead`` could ask in Petasos's place."""
    plain = ahead == A_SHELL_HOOK or _PLAIN_PLUGIN.fullmatch(ahead)
    who = ahead if plain else ANOTHER_PLUGIN
    who = who[0].upper() + who[1:]
    return (
        f"and a person has to say yes to Petasos's own question about it. {who} checks calls "
        "before Petasos, and Hermes may show that question instead, so nobody was asked and "
        "Petasos refused the call."
    )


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
    """Who judges ``command``. A failed probe answers nobody; a late one raises."""
    try:
        return judge(command) if command else CommandJudge.NOBODY
    except HostLate:
        raise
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
    failed: Sequence[str] = (),
    retry_command: RetryCommand | None = None,
    detail: str = "",
) -> str:
    """The model-facing text for one approval ask.

    ``detail`` is a sentence that says what the command does. For a degraded
    scan, each model fault is named with its repair command, and each other
    scanner in ``failed`` by its name.
    """
    label = f"Command (from tool arguments): {excerpt}"
    if rule_key == "petasos.degraded":
        sentences = failure_sentences(faults, failed, retry_command)
        detail = f"{sentences} " if sentences else ""
        return (
            f"Petasos asks for approval before running '{tool_name}'. "
            f"Parameter scan is unreliable (petasos.degraded). {detail}{label}"
        )
    said = f"{detail} " if detail else ""
    return (
        f"Petasos asks for approval before running '{tool_name}'. {said}Rule: {rule_key}. {label}"
    )


def approve_decision(
    tool_name: str,
    session_id: str,
    rule_key: str,
    excerpt: str,
    *,
    logger: logging.Logger,
    faults: Sequence[ModelFault] = (),
    failed: Sequence[str] = (),
    retry_command: RetryCommand | None = None,
    detail: str = "",
) -> Approve:
    """Ask the host to approve one call. Logs the ask on ``logger``."""
    logger.info("PETASOS_APPROVE tool=%s session=%s rule_key=%s", tool_name, session_id, rule_key)
    message = approve_message(
        tool_name,
        rule_key,
        excerpt,
        faults=faults,
        failed=failed,
        retry_command=retry_command,
        detail=detail,
    )
    return Approve(message, rule_key)


_NOBODY_TO_ASK = " A person could approve this call, and nobody can be asked in this run."


def _name_note(tool_name: str) -> str:
    return " (the host shortened this tool's name)" if name_was_shortened(tool_name) else ""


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
    own_file: bool = False,
    dangerous: bool = True,
    nobody: bool = False,
    hidden_by: Callable[[], str] = str,
) -> Block | Approve | None:
    """Decide a dangerous tool call after the guard has allowed it.

    With ``dangerous`` false the tool only reads. Then nothing but what would
    leave through it is considered, and that only when ``egress`` is true.

    ``None`` means the call proceeds. Taint, non-PII findings, a credential or PII
    leaving through an egress sink, a degraded parameter scan, and command-rule
    findings are considered in that order. ``always_approved`` and
    ``degraded_recorded`` are host facts. ``excerpt_for`` runs only when the
    decision is an approval. With ``nobody`` there to answer, a call that would
    be asked about is refused, and its record says ``unattended``.

    A terminal command-rule finding is recorded and not decided here when the
    posture is ``approve``, the host would not grant that approval with nobody
    attached, and ``command_judge`` names a person, or a guardian while
    ``tier`` is below tier1. An unreadable tier keeps the decision here.
    A loaded ``command_checker`` owns the three execution
    rules in ``CHECKER_COMMAND_RULES``. Every remaining command finding must
    have an owner before standing aside. Anything else is decided as before.

    An upload has one judge. Hermes's guardian judges it at every readable tier,
    since asking here as well would be a second question when the guardian passes
    it on. ``own_file`` marks an upload of Hermes's own file, which a guardian
    never judges alone. With ``nobody`` there an upload is refused here, whoever
    the host would put it to. An upload Petasos would ask about is refused too when
    ``hidden_by`` names a plugin whose question a person could see instead.
    """
    asks = posture == "approve" and approve_available
    approve_effective = asks and not yolo and not nobody
    alone = asks and nobody
    unattended = {"decision": "unattended"} if alone else {}
    # Severity does not decide for a credential: only the exit does.
    credentials = tuple(f for f in result.findings if is_credential(f))
    blocking = [f for f in result.findings if blocks(f.severity) and not is_credential(f)]
    non_pii = [f for f in blocking if f.finding_type != "pii"]
    pii = [f for f in blocking if f.finding_type == "pii"]
    command = [f for f in non_pii if str(f.rule_id).startswith(COMMAND_RULE_PREFIX)]
    other = [f for f in non_pii if not str(f.rule_id).startswith(COMMAND_RULE_PREFIX)]

    if egress and namespaces and taint_store is not None:
        tainted_ns = taint_store.tainted_source(session_id, args)
        if tainted_ns is not None:
            reason = f"source-taint egress: {tainted_ns} -> {tool_name}" + _name_note(tool_name)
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

    if other and dangerous:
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

    if credentials and egress:
        top = worst(credentials)
        logger.warning(
            "PETASOS_QUARANTINE tool=%s session=%s — credential to egress sink: %s",
            tool_name,
            session_id,
            top.rule_id,
        )
        emit(
            session_id=session_id,
            tool=tool_name,
            event_type="quarantine",
            severity=top.severity.name,
            rule_id=top.rule_id,
            reason=top.message + _name_note(tool_name),
        )
        return Block(format_content_block("credential_egress", tool_name, credentials))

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
            reason=top.message + _name_note(tool_name),
        )
        return Block(format_content_block("pii_egress", tool_name, tuple(pii)))

    if not dangerous:
        return None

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
                **unattended,
            )
            message = format_content_block(
                "degraded",
                tool_name,
                tuple(blocking),
                faults=result.scanner_faults,
                failed=result.failed_scanners,
                retry_command=retry_command,
            )
            return Block(message + _NOBODY_TO_ASK if alone else message)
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
                failed=result.failed_scanners,
                retry_command=retry_command,
            )

    remaining = [f for f in command if not always_approved(f.rule_id)]
    if remaining:
        top = worst(remaining)
        uploads = [f for f in remaining if f.rule_id == UPLOAD_RULE]
        command_text = _command_text(args)
        owners: list[str] = []
        host_refuses = False
        if (
            posture == "approve"
            and not result.param_scan_degraded
            and canonicalize_tool_name(tool_name) == "terminal"
            and command_text
            # The host may ask in a chat nobody is reading, or let its guardian decide.
            and not (nobody and uploads)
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
                elif (
                    judge is CommandJudge.GUARDIAN
                    and not yolo
                    and not own_file
                    and (tier == "none" or (tier is not None and uploads == unowned))
                ):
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
        ahead = hidden_by() if approve_effective and uploads else ""
        if approve_effective and not ahead:
            return approve_decision(
                tool_name,
                session_id,
                # A key of its own: the host remembers a session answer by it, and
                # the next command may send another file, or this one elsewhere.
                f"{UPLOAD_RULE}.{secrets.token_hex(4)}" if uploads else top.rule_id,
                excerpt_for(),
                logger=logger,
                detail=f"{uploads[0].message} {ONE_CALL}" if uploads else "",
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
            reason=f"{top.message} Its question could be hidden by {ahead}."
            if ahead
            else top.message,
            **({"decision": "not_shown"} if ahead else unattended),
        )
        message = format_content_block("non_pii_param", tool_name, tuple(remaining))
        if ahead:
            message += (
                f" This sends a file to another machine, {not_shown(ahead)} "
                "The person can send it from their own terminal."
            )
        return Block(message + _NOBODY_TO_ASK if alone else message)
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
    ahead of any other denial. A risk state that could not be read ends no
    conversation, so that one is recorded as a block with its reason.
    """
    if result.tier == "tier3" and not result.risk_unread:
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
    count_notice: Callable[[], int] = lambda: 0,
    window_s: float = 0.0,
) -> str | None:
    """Return an annotated tool result, or ``None`` when nothing is prefixed.

    A hidden-instruction finding that is only a notice yields a softer banner
    and its own event, and so does a credential. A ``cause`` yields the unavailable
    banner, followed by the softer ones when there are any. The caller owns the
    event for the cause and its cadence. That banner, and the one for findings,
    names each model fault and its repair command. PII findings produce no
    banner. A scan that hit the length ceiling and found nothing serious
    yields the ceiling banner. ``count_notice`` is called for noticed wording and
    answers how many there have been within ``window_s`` when that is worth saying.
    """

    def noticed(path: Literal["possible", "credential"], possible: list[ScanFinding]) -> str:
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
            path,
            tool_name,
            possible[0],
            len(possible),
            coverage="full" if regime == "full" else None,
        )
        # Only wording adds up. A key is not a sign of a hidden instruction.
        many = count_notice() if path == "possible" else 0
        if many:
            emit(
                session_id=session_id,
                tool=tool_name,
                event_type="notices_added_up",
                rule_id=possible[0].rule_id,
                reason=(
                    f"{many} different tool results within {window_s:g} seconds carried "
                    "wording that may be a hidden instruction"
                ),
            )
            notice += "\n" + many_notices_sentence(many, window_s)
        return notice + "\n\n"

    keys = noticed("credential", [f for f in findings if is_credential(f)])

    def notices() -> str:
        low = [f for f in findings if is_notice(f) and not is_credential(f)]
        return keys + noticed("possible", low)

    if cause is not None:
        notice = format_result_notice(
            "scan_unavailable", tool_name, faults=faults, retry_command=retry_command
        )
        return notice + "\n\n" + notices() + result_text

    blocking = [f for f in findings if blocks(f.severity) and not is_credential(f)]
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
        return notice + "\n\n" + keys + result_text

    told = notices()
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
        return notice + "\n\n" + told + result_text
    return told + result_text if told else None
