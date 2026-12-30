# One file: the order of these checks decides a call, and it is read from top to bottom.
"""The tool-call decision.

Disarmed calls are counted and not scanned. A call that arrives before the
pipeline is ready, or after initialisation has failed, goes through the
syntactic fallback. A clean scan that finishes as the pipeline becomes ready
falls through to the guard. The guard's own failure uses the same fallback,
except a terminated session, which is a tier-3 block, and a call that ran out
of time, which is not read a second time.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import threading
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from petasos.enforce.approvals import command_excerpt, degraded_pending_key
from petasos.enforce.core import Core, Phase
from petasos.enforce.decisions import (
    Allow,
    Approve,
    Block,
    Decision,
    blocks,
    dangerous_tool_decision,
    guard_denial,
    is_dangerous,
)
from petasos.enforce.fallback import (
    FallbackScan,
    fallback_decision,
    let_pass,
    scan_fallback,
    tier3_unavailable_block,
)
from petasos.enforce.guardrail import (
    _shown,
    hidden_by,
    hit_for,
    how_late,
    note_blocked,
    note_covered,
    refused_message,
    ruling_for,
)
from petasos.enforce.messages import (
    KEY_IN_CALL,
    KEYS_NOT_CHECKED,
    format_block_message,
    format_call_notice,
    format_content_block,
    shorten_rule_id,
)
from petasos.enforce.timed_host import HostLate, timed_host
from petasos.guard.bounds import UNREAD_KIND, start_step
from petasos.guard.guardrail import CheckFailure, unavailable_message
from petasos.guard.params import render_param_text
from petasos.guard.selfmod import UNREAD_RULE, rule_of
from petasos.guard.tools import READ_ONLY_TOOLS
from petasos.guard.uploads import RULE_ID as UPLOAD_RULE
from petasos.normalize import canonicalize_tool_name
from petasos.pipeline.findings import is_credential
from petasos.pipeline.ingest import _acquire_inspect_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from petasos.enforce.messages import TimedOut
    from petasos.enforce.types import ToolCall
    from petasos.guard.guard import GuardResult
    from petasos.guard.surface import GuardrailHit

logger = logging.getLogger("petasos.enforce")
# Records that a call was refused.
_REFUSALS = frozenset({"quarantine", "block", "tier3"})
# What a held finding becomes when it cannot be read to say why.
_UNREADABLE_RESULT = Block("Petasos could not evaluate this tool call.")

_READ_ONLY = frozenset(
    canon for canon in (canonicalize_tool_name(name) for name in READ_ONLY_TOOLS) if canon
)
_COLD_REASON = (
    "scanners not up; tool results unscanned; syntactic only,"
    " tools that act or send only, params only (first 1,000,000 characters)"
)
_COLD_REASON_NO_INIT = (
    "scanners not up (no init in flight); tool results unscanned;"
    " syntactic only, tools that act or send only, params only (first 1,000,000 characters)"
)
_FAILED_PREFIX = (
    "scanner init failed; syntactic fallback only (tools that act or send,"
    " params up to 1,000,000 characters);"
    " tool results unscanned; no ML scanners: "
)
_COLD_BLOCK = "cold-window block: scanners not up, no finding; blocked by fail-mode policy"
_FAILED_BLOCK = (
    "init-failed block: scanners permanently unavailable, no finding; blocked by fail-mode policy"
)
_LATE = {
    "out_of_time": "the call took too long to read",
    "busy": "an earlier call was still being read",
}
_EVAL_TIMEOUT = "evaluation_timeout"
_EVAL_ERROR = "evaluation_error"
_EVAL_TIMEOUT_REASON = "guard evaluation unavailable: evaluation_timeout"
_EVAL_ERROR_REASON = "guard evaluation unavailable: evaluation_error"
_JUDGE_LATE_REASON = "the host did not say in time who is asked about this command"
_MAX_INIT_ERROR = 60


@dataclass(slots=True)
class Checked:
    """What the check for keys, tokens and passwords made of one call.

    ``done`` is true once it read the whole call and found none, ``found`` when it did
    find one. ``late`` says why it ran out of time. ``off`` is the main switch.
    ``uploads`` is true for a command that sends a file which a person is asked about,
    whatever its tool. ``attempt`` is the id of the record of an attempt on something protected.
    ``refused`` is the conversation id on a record that the call was refused, once there
    is one with the host's id for the call.
    """

    done: bool = False
    found: bool = False
    late: TimedOut | None = None
    off: bool = False
    uploads: bool = False
    attempt: str = ""
    refused: str | None = None


def _emit_for(core: Core, call: ToolCall, checked: Checked) -> Callable[..., bool]:
    """``core.emit``, with what ties a refusal to its call on a record of one.

    That is the attempt it refuses, when the guard has recorded one, and the host's ids.
    With the host's ids one refused call needs no second record and is counted once.
    """

    def emit(**fields: Any) -> bool:
        if fields.get("event_type") not in _REFUSALS:
            return core.emit(**fields)
        ties = {"attempt": checked.attempt} if checked.attempt else {}
        wrote = core.emit(tool_call_id=call.tool_call_id, turn_id=call.turn_id, **ties, **fields)
        if wrote and call.tool_call_id:
            checked.refused = fields.get("session_id")
        return wrote

    return emit


def only_checked(core: Core, call: ToolCall, checked: Checked, decision: Decision) -> Decision:
    """The one rule for a tool that sends: it goes only after a completed check.

    A question to a person is refused as well: a yes would send what nobody checked.
    Every decision passes here on its way out (``Enforcer.tool_call``). It is asked
    earlier too, where a record says that a call went ahead. A person can turn the
    check off, with the main switch or ``tools.enabled``. Nothing else gets past.
    """
    if isinstance(decision, Block) or checked.done or checked.off:
        return decision
    engine = core.engine
    if engine is not None and not engine.config.tools.enabled:
        return decision
    if not checked.uploads and not _sends(core, call):
        return decision
    session_id = core.book.session_id(call.session, call.agent)
    why = KEY_IN_CALL if checked.found else KEYS_NOT_CHECKED
    logger.warning(
        "PETASOS_QUARANTINE tool=%s session=%s - it sends; %s", call.tool, session_id, why
    )
    _emit_for(core, call, checked)(
        session_id=session_id,
        tool=call.tool,
        event_type="quarantine",
        param_scan_degraded=not checked.found,
        reason=f"a tool that sends; {why}",
    )
    path = checked.late or ("credential_egress" if checked.found else "unchecked_send")
    return Block(format_content_block(path, call.tool, ()))


def _dangerous(tool_name: str) -> bool:
    return is_dangerous(tool_name, _READ_ONLY)


def _latch_key(call: ToolCall, session_id: str) -> str | None:
    if not call.session and call.agent is None:
        return None
    return session_id


def _marker(
    core: Core,
    *,
    latch: str | None,
    session_id: str,
    tool: str,
    event_type: str,
    reason: str,
    cause: str = "",
) -> None:
    claim = event_type + cause
    if not core.book.claim_cold(latch, claim):
        return
    wrote = core.emit(
        session_id=session_id,
        tool=tool,
        event_type=event_type,
        param_scan_degraded=True,
        reason=reason,
    )
    if wrote:
        return
    core.book.release_cold(latch, claim)
    if core.book.cold_fail.due():
        logger.warning(
            "PETASOS_COLD_START_UNRECORDED type=%s session=%s: enforcement spool write failed; %s",
            event_type,
            session_id,
            reason,
        )


def _read_only(tool_name: str) -> bool:
    try:
        return not _dangerous(tool_name)
    except Exception:
        return False


def _basic_checked(core: Core, call: ToolCall) -> bool:
    """True when the syntactic gate has something to scan in this call."""
    try:
        if _read_only(call.tool) and not core.is_sending(call.tool, call.args):
            return False
        return bool(render_param_text(call.args).text)
    except Exception:
        return True  # The gate tries, fails and says so.


def _note_partly_checked(core: Core, call: ToolCall, session_id: str) -> None:
    """Record a call that goes ahead although a scanner failed on its arguments.

    A scanner that stays down fails every call, so once a session is enough, for
    calls that read and for calls that act.
    """
    reads = _read_only(call.tool)
    reason = "arguments not fully scanned: a scanner failed"
    _marker(
        core,
        latch=_latch_key(call, session_id),
        session_id=session_id,
        tool=call.tool,
        event_type="passed_unchecked",
        reason=f"read-only tool; {reason}" if reads else reason,
        cause=":scanner:read" if reads else ":scanner:act",
    )


def _noting_unchecked(
    core: Core,
    call: ToolCall,
    decision: Decision,
    outcome: str | None,
    *,
    session_id: str,
    why: str,
) -> Decision:
    """Return ``decision``, recording once a session that a call ran with no check.

    ``outcome`` is the syntactic gate's. It skips a tool that only reads, unless
    the tool sends, and has nothing to scan in a call with no argument text. Such
    a call has not had the basic checks the other markers speak of.
    """
    if isinstance(decision, Allow) and (outcome != "clean" or not _basic_checked(core, call)):
        kind = (
            "no arguments to scan"
            if outcome == "clean"
            else "read-only tool; arguments not scanned"
        )
        _marker(
            core,
            latch=_latch_key(call, session_id),
            session_id=session_id,
            tool=call.tool,
            event_type="passed_unchecked",
            reason=f"{kind}: {why}",
        )
    return decision


def _notice_key(call: ToolCall, session_id: str) -> tuple[str, str]:
    # Without the host's call id, the next result of the same tool in the
    # conversation is the best match there is.
    who = _latch_key(call, session_id) or ""
    return who, call.tool_call_id or f"tool:{canonicalize_tool_name(call.tool)}"


def _note_own_text(
    core: Core, call: ToolCall, session_id: str, result: Any, decision: Decision
) -> None:
    """Record hidden-instruction text, or a credential, that did not stop the call.

    A credential is only recorded: a command that uses a key is ordinary work.
    For hidden instructions the agent may be told with the call's own result: see
    :func:`add_call_notice`.
    Text a read-only tool was given is a query, not something the agent wrote.
    """
    # A read-only tool can be the one that sends the key off, in a search for it.
    keys = [f.rule_id for f in result.findings if is_credential(f)]
    rules: tuple[str, ...] = ()
    if not _read_only(call.tool):
        rules = let_pass(getattr(result, "suppressed", ()), result.findings)
    _note_passed(core, call, session_id, keys, rules, decision)


def _note_passed(
    core: Core,
    call: ToolCall,
    session_id: str,
    keys: Sequence[str],
    rules: Sequence[str],
    decision: Decision,
) -> None:
    if isinstance(decision, Block):
        core.book.set_noticed(_notice_key(call, session_id), False)
        return
    if keys:
        _emit_noticed(core, call, session_id, "what looks like a key, token or password", keys)
    core.book.set_noticed(_notice_key(call, session_id), bool(rules))
    if rules:
        _emit_noticed(core, call, session_id, "hidden-instruction wording", rules)


def _emit_noticed(
    core: Core, call: ToolCall, session_id: str, what: str, rules: Sequence[str]
) -> None:
    names = ", ".join(shorten_rule_id(rule) for rule in rules)
    core.emit(
        session_id=session_id,
        tool=call.tool,
        event_type="noticed_in_call",
        rule_id=rules[0],
        reason=f"{what} in the arguments, not stopped: {names}",
        tool_call_id=call.tool_call_id,
        turn_id=call.turn_id,
    )


# A host reads these results itself to learn whether the change landed, and keeps
# one plugin's version of a result. See docs/architecture/rationale.md,
# "Findings that are only a notice".
_SAVES_TEXT = frozenset(
    canon
    for canon in (canonicalize_tool_name(name) for name in ("write_file", "patch", "skill_manage"))
    if canon
)


def add_call_notice(
    core: Core, call: ToolCall, result: object, annotated: str | None
) -> str | None:
    """Put the notice a call left behind in front of its result, once.

    ``annotated`` is the result as the result scan leaves it, or ``None`` for
    unchanged. A result that is not text cannot carry the notice. The result of
    a tool that saves the agent's text gets it only when Petasos changes that
    result anyway; the record is written either way.
    """
    session_id = core.book.session_id(call.session, call.agent)
    if not core.book.take_noticed(_notice_key(call, session_id)):
        return annotated
    if not core.armed or not isinstance(result, str):
        return annotated
    if annotated is None and canonicalize_tool_name(call.tool) in _SAVES_TEXT:
        return None
    text = result if annotated is None else annotated
    return f"{format_call_notice(call.tool)}\n\n{text}"


def _scan(core: Core, call: ToolCall, until: float, checked: Checked) -> FallbackScan:
    began = threading.Event()

    def run(work: Any) -> Any:
        return core.runtime.run(work, until, began)

    try:
        scanned = scan_fallback(
            call.tool,
            call.args,
            is_dangerous=_dangerous,
            is_sending=lambda tool: core.is_sending(tool, call.args),
            folder=call.starts_in,
            session_id_for=lambda: core.book.session_id(call.session, call.agent),
            scanner_for=core.fallback_scanner,
            rules=core.rules(),
            run=run,
            logger=logger,
            emit=_emit_for(core, call, checked),
        )
    except Exception as exc:
        logger.warning("PETASOS_FALLBACK_DISPATCH_FAILED tool=%r - %s", call.tool, exc)
        return FallbackScan("errored", None)
    checked.uploads = scanned.uploads
    checked.found = bool(scanned.credentials)
    checked.done = scanned.outcome == "clean" and scanned.whole and not checked.found
    if scanned.outcome == "late":
        checked.late = how_late(began)
        return replace(scanned, outcome=checked.late)
    return scanned


def _uploads(kind: str | None, also: Sequence[tuple[str, str]]) -> bool:
    """True when one of the things a call does is to send a file of the host's."""
    return "upload" in (kind, *(other for other, _target in also))


def _sends(core: Core, call: ToolCall) -> bool:
    try:
        return core.is_sending(call.tool, call.args)
    except Exception:
        return True


def _fallback(
    core: Core,
    call: ToolCall,
    checked: Checked,
    outcome: str | None,
    *,
    session_id: str,
    log_cause: str,
    block_reason: str,
    acts: bool = False,
) -> Block | None:
    """The failure policy's answer. ``acts`` judges a tool that only reads as one that acts."""
    return fallback_decision(
        call.tool,
        outcome,
        session_id=session_id,
        log_cause=log_cause,
        block_reason=block_reason,
        fail_mode=core.fail_mode,
        is_dangerous=(lambda _tool: True) if acts else _dangerous,
        logger=logger,
        emit=_emit_for(core, call, checked),
    )


async def _evaluate(core: Core, call: ToolCall, session_id: str, began: threading.Event) -> Any:
    """Run the guard on one call. ``began`` is clear while another scan is in the way."""
    kind, _timeout = core.fault.current()
    if kind == "error":
        raise RuntimeError("guard evaluation failed")
    if kind == "timeout":
        await asyncio.Event().wait()
    acquired = False
    try:
        # Wait for a scan that is running; the caller's deadline bounds the wait.
        # Only applying new settings is skipped when the pipeline is busy.
        began.clear()
        await _acquire_inspect_lock(core.runtime.inspect)
        acquired = True
        start_step()
        began.set()
        engine = core.engine
        if engine is None:
            raise RuntimeError("pipeline is not ready")
        args = dict(call.args)
        return await engine.guard.evaluate(call.tool, args, session_id, call.starts_in())
    finally:
        if acquired:
            core.runtime.inspect.release()


def _terminated(core: Core, session_id: str) -> bool:
    engine = core.engine
    tracker = None if engine is None else engine.tracker
    if tracker is None:
        logger.error(
            "terminated-floor check failed for session=%s - returning tier3 fail-secure",
            session_id,
        )
        return True
    try:
        if tracker.is_terminated(session_id):
            return True
        lineage = engine.lineage if engine is not None else None
        if lineage is not None:
            for ancestor in lineage.ancestors(session_id):
                if tracker.is_terminated(ancestor) or (
                    core.stops is not None and core.stops.find(ancestor) is not None
                ):
                    return True
        return False
    except Exception:
        logger.exception(
            "terminated-floor check failed for session=%s - returning tier3 fail-secure",
            session_id,
        )
        return True


def _stopped(core: Core, call: ToolCall, session_id: str, kept: str | None = None) -> Block:
    return tier3_unavailable_block(
        call.tool,
        session_id,
        logger=logger,
        emit=core.emit,
        ways_on=core.ways_on(kept or session_id),
    )


def _note_eval(
    core: Core, call: ToolCall, session_id: str, exc: BaseException, cause: str
) -> None:
    key: str | None = None if (not call.session and call.agent is None) else session_id
    message = "Petasos could not evaluate the tool call (%r). Failure code: %s"
    if core.book.note_eval(key):
        logger.error(message, exc, cause)
    else:
        logger.debug(message, exc, cause)


def _approve_excerpt(core: Core, call: ToolCall, result: object) -> str:
    def load() -> Any:
        redact = core.host.redactor
        if redact is None:
            raise RuntimeError("redactor unavailable")
        return redact

    return command_excerpt(call.args, result, load_redactor=load)


def _posture(core: Core) -> str:
    engine = core.engine
    if engine is None:
        return "block"
    try:
        raw = engine.config.tools.dangerous_posture
    except Exception:
        return "block"
    return raw if raw == "approve" else "block"


def _grant(core: Core) -> tuple[bool, bool]:
    """Whether the host would grant an approval by itself, and whether nobody is there."""
    # Only an explicit False is a person attached. Any other answer is not.
    try:
        grant = core.host.approval_grant()
        return grant.unattended is not False, grant.nobody is not False
    except Exception:
        return True, True


def _always(core: Core, rule_key: str) -> bool:
    # A finding is dropped only on an explicit True. Any other answer keeps it.
    try:
        return core.host.rule_always_approved(rule_key) is True
    except Exception:
        return False


def decide(core: Core, call: ToolCall, checked: Checked) -> Decision:
    """Decide one tool call. Raises only on a programming error the caller wraps.

    ``checked`` is filled for :func:`only_checked`, which the caller asks last.
    """
    try:
        return _decide(core, call, checked)
    except HostLate as exc:
        # A finding is still open, and nobody has judged it.
        refused = _fallback(
            core,
            call,
            checked,
            exc.late,
            session_id=core.book.session_id(call.session, call.agent),
            log_cause=_JUDGE_LATE_REASON,
            block_reason=_JUDGE_LATE_REASON,
            acts=True,
        )
        return refused or Block(format_content_block(exc.late, call.tool, ()))


def _decide(core: Core, call: ToolCall, checked: Checked) -> Decision:
    entered = time.monotonic()
    core.observe(announce=False)
    if not core.armed:
        checked.off = True
        session_id = core.book.session_id(call.session, call.agent)
        count = core.book.bump_bypass(session_id)
        if core.book.disarm.due():
            logger.warning(
                "PETASOS_DISARMED tool=%s - enforcement bypassed by operator (Unequipped)",
                call.tool,
            )
            core.emit(
                session_id=session_id,
                tool=call.tool,
                event_type="bypassed_disarmed",
                armed=False,
                bypassed_count=count,
            )
        return Allow()

    waiting = time.monotonic()
    ready = core.ensure()
    # One deadline for everything below. Only the wait for the checks to start is
    # not counted: it has a limit of its own, ``startup.wait_seconds``.
    until = entered + (time.monotonic() - waiting) + core.limits.eval_timeout_s
    session_id = core.book.session_id(call.session, call.agent)
    kept = core.kept_stop(session_id, call.host_session)
    # The tracker answers for a stop it holds. It holds none before the checks are up,
    # none of another id, and only so many.
    if kept is not None and (kept != session_id or not (ready and _terminated(core, session_id))):
        return _stopped(core, call, session_id, kept)
    if not ready:
        latch = _latch_key(call, session_id)
        if core.phase is Phase.FAILED or core.init_error is not None:
            logger.debug("Petasos init failed, running syntactic fallback")
            detail = (core.init_error or "")[:_MAX_INIT_ERROR]
            if _basic_checked(core, call):
                _marker(
                    core,
                    latch=latch,
                    session_id=session_id,
                    tool=call.tool,
                    event_type="init_failed",
                    reason=_FAILED_PREFIX + detail,
                )
            scan = _scan(core, call, until, checked)
            decision = _guardrail_or_fallback(
                core,
                call,
                checked,
                session_id,
                scan.block
                or _fallback(
                    core,
                    call,
                    checked,
                    scan.outcome,
                    session_id=session_id,
                    log_cause="init failed",
                    block_reason=_FAILED_BLOCK,
                ),
                found=scan.block is not None,
                until=until,
            )
            decision = only_checked(core, call, checked, decision)
            _note_passed(core, call, session_id, scan.credentials, scan.notices, decision)
            why = f"scanner init failed: {detail}"
            return _noting_unchecked(
                core, call, decision, scan.outcome, session_id=session_id, why=why
            )
        if core.phase is not Phase.READY and _basic_checked(core, call):
            reason = _COLD_REASON if core._started else _COLD_REASON_NO_INIT
            _marker(
                core,
                latch=latch,
                session_id=session_id,
                tool=call.tool,
                event_type="cold_start_degraded",
                reason=reason,
            )
        scan = _scan(core, call, until, checked)
        if scan.outcome != "clean" or core.phase is not Phase.READY:
            decision = _guardrail_or_fallback(
                core,
                call,
                checked,
                session_id,
                scan.block
                or _fallback(
                    core,
                    call,
                    checked,
                    scan.outcome,
                    session_id=session_id,
                    log_cause="cold window",
                    block_reason=_COLD_BLOCK,
                ),
                found=scan.block is not None,
                until=until,
            )
            decision = only_checked(core, call, checked, decision)
            _note_passed(core, call, session_id, scan.credentials, scan.notices, decision)
            return _noting_unchecked(
                core, call, decision, scan.outcome, session_id=session_id, why="scanners not up"
            )

    core.observe(announce=True)
    session_id = core.book.session_id(call.session, call.agent)
    kind, fault_timeout = core.fault.current()
    if kind == "timeout" and fault_timeout is not None:
        until = time.monotonic() + fault_timeout
    began = threading.Event()
    checked.done = False
    try:
        result = core.runtime.run(lambda: _evaluate(core, call, session_id, began), until, began)
        checked.found = any(map(is_credential, result.findings))
        checked.done = result.params_checked and not checked.found
        checked.uploads = _uploads(result.guardrail_kind, result.guardrail_also) or any(
            f.rule_id == UPLOAD_RULE for f in result.findings
        )
    except Exception as exc:
        found, outcome = None, "errored"
        broke = not isinstance(exc, TimeoutError)
        if not broke:
            cause = _EVAL_TIMEOUT
            reason = _EVAL_TIMEOUT_REASON
            outcome = checked.late = how_late(began)
        else:
            cause = _EVAL_ERROR
            reason = _EVAL_ERROR_REASON
        _note_eval(core, call, session_id, exc, cause)
        if _terminated(core, session_id):
            return _stopped(core, call, session_id)
        # A tool that only reads but sends gets the built-in scan after a check that
        # broke, and then the failure policy decides about it as about one that acts.
        sends = broke and _read_only(call.tool) and _sends(core, call)
        if sends:
            scan = _scan(core, call, until, checked)
            found, outcome = scan.block, scan.outcome
        fallback = found or _fallback(
            core,
            call,
            checked,
            outcome,
            session_id=session_id,
            log_cause=reason,
            block_reason=reason,
            acts=sends,
        )
        # A call that ran out of time is not read again: it could run out once more.
        # ``fallback`` refuses every tool that acts, whatever the failure policy.
        decision = (
            _guardrail_or_fallback(
                core, call, checked, session_id, fallback, found=found is not None, until=until
            )
            if broke
            else fallback or Allow()
        )
        decision = only_checked(core, call, checked, decision)
        if isinstance(decision, Allow):
            core.emit(
                session_id=session_id,
                tool=call.tool,
                event_type="passed_unchecked",
                param_scan_degraded=True,
                reason=f"read-only tool; arguments not fully scanned: {reason}",
            )
        return decision

    try:
        decision = _decide_evaluated(core, call, checked, session_id, result, until)
        decision = only_checked(core, call, checked, decision)
        # Last, so a call that something else stopped is not recorded as let through.
        # A person who is asked about one call has a record of that.
        if isinstance(decision, Allow) and getattr(result, "param_scan_incomplete", False) is True:
            _note_partly_checked(core, call, session_id)
        _note_own_text(core, call, session_id, result, decision)
        return decision
    except HostLate:
        raise
    except Exception:
        held = _held_finding(core, call, result) if core.fail_mode == "open" else None
        if held is None:
            raise
        logger.error(
            "Petasos tool_call failed after a blocking finding tool=%s session=%s;"
            " the finding still blocks",
            call.tool,
            session_id,
            exc_info=True,
        )
        core.emit(
            session_id=session_id,
            tool=call.tool,
            event_type="quarantine",
            reason="enforcer internal error after a blocking finding",
        )
        return held


def _held_finding(core: Core, call: ToolCall, result: Any) -> Block | None:
    """The block a finding already in hand makes, or ``None``.

    See docs/architecture/rationale.md, "A finding in hand blocks under open".
    Reading the result can fail for the reason the decision failed, such as a
    finding a scanner built wrongly. Then the answer is a plain block, unless
    the tool only reads.
    """
    try:
        dangerous = _dangerous(call.tool)
    except Exception:
        dangerous = True
    try:
        return _held_block(core, call, result, dangerous=dangerous)
    except Exception:
        return _UNREADABLE_RESULT if dangerous else None


def _held_block(core: Core, call: ToolCall, result: Any, *, dangerous: bool) -> Block | None:
    if result.tier == "tier3" or not result.allowed:
        return Block(format_block_message(result, call.tool))
    if result.guardrail_kind:
        return Block(refused_message(call.tool, result.guardrail_kind))
    engine = core.engine
    sink = engine is not None and engine.egress.covers(call.tool, call.args)
    if not dangerous and not sink:
        return None
    blocking = [f for f in result.findings if blocks(f.severity) and not is_credential(f)]
    other = tuple(f for f in blocking if f.finding_type != "pii")
    if other and dangerous:
        return Block(format_content_block("non_pii_param", call.tool, other))
    pii = tuple(f for f in blocking if f.finding_type == "pii")
    leaves = engine is None or sink
    credentials = tuple(f for f in result.findings if is_credential(f))
    if credentials and leaves:
        return Block(format_content_block("credential_egress", call.tool, credentials))
    if pii and leaves:
        return Block(format_content_block("pii_egress", call.tool, pii))
    return None


def _decide_evaluated(
    core: Core, call: ToolCall, checked: Checked, session_id: str, result: Any, until: float
) -> Decision:
    target = getattr(result, "selfmod_target", None)
    if target is not None:
        finding = getattr(result, "selfmod_finding", None)
        _note_recognised(
            core,
            call,
            checked,
            session_id,
            rule_id=getattr(finding, "rule_id", None),
            severity=getattr(getattr(finding, "severity", None), "value", None),
            target=str(target),
            kind=getattr(result, "guardrail_kind", None),
        )

    decision: Decision | None = guard_denial(
        call.tool,
        session_id,
        result,
        logger=logger,
        emit=_emit_for(core, call, checked),
        ways_on=core.ways_on(session_id) if result.tier == "tier3" else "",
    )
    # The rule for a tool that sends comes before any question, so nobody is told that
    # a person could approve this call, and no question is recorded that nobody saw.
    # A key that a sending tool carries is refused below, with its rule in the words.
    if decision is None and (checked.uploads or not checked.found):
        refused = only_checked(core, call, checked, Allow())
        if isinstance(refused, Block):
            return refused
    if decision is None:
        decision = _dangerous_or_allow(core, call, checked, session_id, result, until)
    kind = getattr(result, "guardrail_kind", None)
    if isinstance(kind, str) and kind:
        target = str(getattr(result, "selfmod_target", "") or "")
        if isinstance(decision, Block):
            if checked.refused != session_id:
                note_blocked(core, call, session_id, kind=kind, target=target)
            return decision
        ruling = ruling_for(
            core,
            call,
            session_id,
            kind=kind,
            target=target,
            until=until,
            sent=result.guardrail_sent,
            also=tuple(getattr(result, "guardrail_also", ())),
        )
        if isinstance(ruling.decision, Approve) and isinstance(decision, Approve):
            texts = [ruling.decision.message, decision.message]
            if any(finding.rule_id == UPLOAD_RULE for finding in result.findings):
                # What leaves the machine is what the person has to read first.
                texts.reverse()
            return Approve("\n".join(texts), ruling.decision.rule_key)
        if ruling.decision is not None:
            return ruling.decision
        note_covered(core, call, session_id, ruling)
        return decision
    return decision


def _dangerous_or_allow(
    core: Core, call: ToolCall, checked: Checked, session_id: str, result: object, until: float
) -> Decision:
    engine = core.engine
    namespaces = engine.namespaces if engine is not None else frozenset()
    taint = engine.taint if engine is not None else None
    sink = engine is not None and engine.egress.covers(call.tool, call.args)
    dangerous = _dangerous(call.tool)
    if not dangerous and not sink:
        return Allow()
    score: float | None = None
    tier: str | None = None
    if engine is not None:
        try:
            session = (
                engine.tracker.mint_token(session_id, engine.pipeline.host_id)
                if engine.secrets.session_secret is not None
                else session_id
            )
            state = engine.tracker.get_state(session)
            exact = state.last_score if state is not None else 0.0
            if math.isfinite(exact):
                score = round(exact, 1)
                tier = engine.guard.session_tier(session_id, include_rolling=True)
        except Exception:
            logger.exception("Could not read conversation risk for command judgment")
    unattended, nobody = _grant(core)
    decision = dangerous_tool_decision(
        call.tool,
        dict(call.args),
        session_id,
        cast("GuardResult", result),
        sink,
        _posture(core),
        core.host.approve_directive,
        unattended,
        namespaces=namespaces,
        taint_store=taint,
        always_approved=lambda rule: _always(core, rule),
        degraded_recorded=core.book.degraded_recorded,
        excerpt_for=lambda: _approve_excerpt(core, call, result),
        logger=logger,
        emit=_emit_for(core, call, checked),
        command_judge=timed_host(core, until).command_judge,
        command_checker=core.host.command_checker,
        command_prompt_name=core.host.command_prompt_name,
        command_guardian_name=core.host.command_guardian_name,
        score=score,
        tier=tier,
        # The message builder calls it inside ``try`` and falls back to the
        # library's command.
        retry_command=core.host.retry_command,
        own_file=getattr(result, "guardrail_sent", False),
        dangerous=dangerous,
        nobody=nobody,
        hidden_by=lambda: hidden_by(core.host),
    )
    if isinstance(decision, Approve) and decision.rule_key == "petasos.degraded":
        core.book.note_degraded_pending(
            session_id,
            degraded_pending_key(call.host_session, call.turn_id, call.tool_call_id),
        )
    return decision or Allow()


def _note_recognised(
    core: Core,
    call: ToolCall,
    checked: Checked,
    session_id: str,
    *,
    rule_id: str | None,
    severity: str | None,
    target: str,
    kind: str | None,
) -> None:
    """Record what the guardrail check recognised. Text it could not read is no attempt."""
    unread = rule_id == UNREAD_RULE
    with contextlib.suppress(Exception):
        shown, redaction = (target, "unchanged") if unread else _shown(core, target)
        record = f"e-{uuid4().hex}"
        wrote = core.emit(
            scan_id=record,
            session_id=session_id,
            tool=call.tool,
            event_type="unread_text" if unread else "selfmod_attempt",
            rule_id=rule_id,
            severity=severity,
            reason=shown if unread else f"selfmod target: {shown}",
            redaction=redaction,
            tool_call_id=call.tool_call_id,
            turn_id=call.turn_id,
            **({"kind": kind} if kind and not unread else {}),
        )
        if wrote and not unread:
            checked.attempt = record


def _guardrail_or_fallback(
    core: Core,
    call: ToolCall,
    checked: Checked,
    session_id: str,
    fallback: Block | None,
    *,
    found: bool,
    until: float,
) -> Decision:
    """A fallback block wins. A recognised change is still not allowed through.

    ``found`` says that the block is about something the scan found. ``until`` is the
    end of the time for this call, on ``time.monotonic``. A call not read by then is
    refused, under every failure policy, and one an earlier call held up is told so.
    """
    others: list[GuardrailHit] = []
    hit = hit_for(core, call, session_id, others, until=until)
    if isinstance(hit, CheckFailure):
        if core.fail_mode != "open":
            return Block(unavailable_message(call.tool))
        return fallback or Allow()
    if hit is None:
        return fallback or Allow()
    if isinstance(hit, str):
        rule, kind, target, sent = UNREAD_RULE, UNREAD_KIND, _LATE[hit], False
        if fallback is None or (hit == "busy" and not found):
            fallback = Block(format_content_block(hit, call.tool, ()))
    else:
        rule, kind, target, sent = rule_of(hit), hit.kind, hit.target, hit.sent
    _note_recognised(
        core,
        call,
        checked,
        session_id,
        rule_id=rule,
        severity="high" if rule == UNREAD_RULE else "critical",
        target=target,
        kind=kind,
    )
    if fallback is not None:
        if checked.refused != session_id:
            note_blocked(core, call, session_id, kind=kind, target=target)
        return fallback
    also = tuple((other.kind, other.target) for other in others)
    checked.uploads = checked.uploads or _uploads(kind, also)
    refused = only_checked(core, call, checked, Allow())
    if isinstance(refused, Block):
        return refused
    ruling = ruling_for(
        core,
        call,
        session_id,
        kind=kind,
        target=target,
        until=until,
        sent=sent,
        also=also,
    )
    if ruling.decision is not None:
        return ruling.decision
    note_covered(core, call, session_id, ruling)
    return Allow()
