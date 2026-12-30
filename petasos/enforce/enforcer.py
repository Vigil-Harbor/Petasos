"""The host-facing enforcement object.

One ``Enforcer`` owns its pipeline, its loops, and its counters. Two
enforcers in one process do not share them. Construct it, call ``start``,
and pass each host hook to the matching method.

Threading. ``start`` returns before initialisation finishes. ``tool_call``,
``tool_result``, ``tool_finished``, ``session_started``, ``subagent_started``,
``subagent_stopped``, ``session_branched``, ``approval_requested``, ``approval_answered``,
``refresh``, ``status``, and ``session_tier`` may run at the same time, on
the threads the host uses for hooks. They serialise pipeline access on the
enforcer's loops. ``close`` is idempotent and may run alongside them; after
it returns, further calls do not scan.

A host-facing method does not raise. A failure becomes a decision under the
configured fail mode, or leaves a result unchanged, and is logged.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import replace
from functools import cache
from typing import TYPE_CHECKING, cast

from petasos.enforce.calls import (
    Checked,
    _terminated,
    add_call_notice,
    decide,
    only_checked,
)
from petasos.enforce.core import Core, Phase
from petasos.enforce.decisions import Allow, Block, Decision
from petasos.enforce.fallback import tier3_unavailable_block
from petasos.enforce.messages import format_content_block, format_result_notice
from petasos.enforce.observe import (
    approval_answered,
    approval_requested,
    session_branched,
    session_started,
    subagent_started,
    subagent_stopped,
    tier_of,
)
from petasos.enforce.results import finished, transform
from petasos.enforce.types import (
    ApprovalNotice,
    Clock,
    EvaluationFault,
    EventSink,
    HostInfo,
    InitGate,
    Limits,
    SettingsSource,
    Status,
    ToolCall,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from petasos.model import Scanner
    from petasos.scanners.registry import ScannerSpec

logger = logging.getLogger("petasos.enforce")

_CLOSED_CALL = Block("Petasos could not evaluate this tool call.")


class Enforcer:
    """Stateful enforcement for one host process.

    ``source`` returns the current settings snapshot. ``host`` says what that
    host can do. ``events`` receives enforcement events; omit it and pass
    ``spool_path`` to use a signed spool at that path. ``clock`` supplies
    monotonic time for the startup wait, log windows, grants, risk scores,
    lineage and alerts. ``scanners`` are added after the registry's own
    scanners. ``registry`` defaults to the built-in registry. ``limits``
    are this object's deadlines. ``init`` holds or fails background
    initialisation. ``evaluation`` replaces the guard when a test needs the
    failure arms. ``stops_path`` names a file that keeps stopped conversations
    stopped after a restart; without it a stop lasts as long as this object.

    ``start`` is non-blocking. ``close`` stops the background threads.
    """

    def __init__(
        self,
        source: SettingsSource,
        *,
        host: HostInfo | None = None,
        events: EventSink | None = None,
        clock: Clock | None = None,
        scanners: Sequence[Scanner] = (),
        registry: tuple[ScannerSpec, ...] | None = None,
        limits: Limits | None = None,
        init: InitGate | None = None,
        evaluation: EvaluationFault | None = None,
        spool_path: str | None = None,
        stops_path: str | None = None,
    ) -> None:
        self._core = Core(
            source,
            host=host if host is not None else HostInfo(),
            events=events,
            clock=clock,
            scanners=scanners,
            registry=registry,
            limits=limits,
            init=init,
            evaluation=evaluation,
            spool_path=spool_path,
            stops_path=stops_path,
        )

    def start(self) -> None:
        """Begin background initialisation and return without waiting."""
        try:
            self._core.start()
        except Exception:
            logger.exception("Petasos start failed")

    def settle(self, timeout: float = 30.0) -> bool:
        """Wait until initialisation has finished or ``timeout`` elapses.

        Returns whether it finished. The tool-call path has its own shorter
        wait; this is for a host that wants the pipeline before the first call.
        """
        try:
            return self._core.settle(timeout)
        except Exception:
            logger.exception("Petasos settle failed")
            return False

    def tool_call(self, call: ToolCall) -> Decision:
        """Decide a tool call that is about to run. Never raises."""
        if self._core._closed:
            return _CLOSED_CALL
        decision: Decision | None = None
        key = None
        reservation = None
        checked = Checked()
        try:
            if callable(call.folder):
                original = call

                @cache
                def folder_once() -> str:
                    # starts_in catches host failures as unknown. Cache that answer
                    # too, for this invocation only, without calling the host here.
                    return cast("str", original.starts_in())

                call = replace(call, folder=folder_once)
            session_id = self._core.book.session_id(call.session, call.agent)
            with self._core.replays.lock:
                key = self._core.replays.key(call, session_id)
                reused = self._core.replays.allowed(key)
                reservation = None if reused else self._core.replays.reserve(key)
            # A stop that came after the first answer wins over it.
            if reused:
                up = self._core.phase is Phase.READY
                reused = not (
                    self._core.kept_stop(session_id, call.host_session)
                    or (up and _terminated(self._core, session_id))
                )
            if reused:
                decision = Allow()
            else:
                decision = only_checked(
                    self._core, call, checked, decide(self._core, call, checked)
                )
                with self._core.replays.lock:
                    self._core.replays.finish(key, reservation, decision)
        except Exception as exc:
            logger.error("Petasos tool_call failed: %s", exc, exc_info=True)
            with contextlib.suppress(Exception), self._core.replays.lock:
                self._core.replays.cancel(key, reservation)
            if decision is None:
                decision = self._failed_call(call, checked)
        return _CLOSED_CALL if self._core._closed else decision

    def tool_result(
        self, call: ToolCall, result: object, *, timeout: float | None = None
    ) -> str | None:
        """Annotate a tool result, or return ``None`` to leave it unchanged.

        A call that carried hidden-instruction text and was not stopped has its
        notice put in front of its result here, whatever the tool.

        ``timeout`` optionally caps the entire scan wait, including queueing.
        Omit it to use the configured scanner timeout plus the result margin.
        Never raises. An unexpected scan failure adds an unavailable notice
        to a nonempty string result, preserving the entire original text.
        """
        if self._core._closed:
            return None
        annotated = self._scan_result(call, result, timeout)
        try:
            return add_call_notice(self._core, call, result, annotated)
        except Exception:
            logger.exception("Petasos could not add its notice about tool=%s", call.tool)
            return annotated

    def _scan_result(self, call: ToolCall, result: object, timeout: float | None) -> str | None:
        try:
            return transform(self._core, call, result, timeout=timeout)
        except Exception as exc:
            logger.warning(
                "PETASOS_RESULT_SCAN_ERROR tool=%s: %r; content passed through untouched",
                call.tool,
                exc,
            )
            if isinstance(result, str) and result:
                return format_result_notice("scan_unavailable", call.tool) + "\n\n" + result
            return None

    def tool_finished(self, call: ToolCall, result: str = "", *, duration_ms: int = 0) -> None:
        """Record bookkeeping for a call that has finished. Never raises."""
        if self._core._closed:
            return
        try:
            finished(self._core, call, result, duration_ms)
        except Exception as exc:
            logger.debug("Petasos tool_finished failed: %s", exc)

    def session_started(self, session_id: str = "") -> None:
        """Note a session start. Never raises."""
        try:
            session_started(self._core, session_id)
        except Exception:
            logger.debug("Petasos session_started failed")

    def subagent_started(self, child: str, parent: str) -> None:
        """Record a sub-agent edge. Never raises."""
        try:
            subagent_started(self._core, child, parent)
        except Exception:
            logger.debug("Petasos subagent_started failed")

    def subagent_stopped(self, child: str) -> None:
        """Drop a sub-agent edge. Never raises."""
        try:
            subagent_stopped(self._core, child)
        except Exception:
            logger.debug("Petasos subagent_stopped failed")

    def session_branched(self, child: str, parent: str) -> None:
        """Stop ``child`` at once if ``parent``, which it was copied from, is stopped.

        Otherwise nothing happens: a branch is its own conversation, so a later
        stop of either one leaves the other alone. Safe to repeat. Never raises.
        """
        try:
            session_branched(self._core, child, parent)
        except Exception:
            logger.debug("Petasos session_branched failed")

    def approval_requested(self, notice: ApprovalNotice) -> None:
        """Record an approval request. Never raises."""
        try:
            approval_requested(self._core, notice)
        except Exception:
            logger.debug("PETASOS_APPROVAL emit failed")

    def approval_answered(self, notice: ApprovalNotice) -> None:
        """Record an approval answer. Never raises."""
        try:
            approval_answered(self._core, notice)
        except Exception:
            logger.debug("PETASOS_APPROVAL emit failed")

    def refresh(self) -> None:
        """Apply the current snapshot now, without the live-change log line.

        A host calls this when it has switched settings for a reason it logs
        itself, such as a profile change. A later tool call does not log that
        same change again. Restart-only changes are still reported.
        """
        if self._core._closed:
            return
        try:
            with self._core._settings_lock:
                self._core.observe(announce=False)
                self._core.apply_pending(announce=False, wait=self._core.limits.eval_timeout_s)
        except Exception as exc:
            self._core.reject_settings(f"apply failed: {exc}")

    def status(self) -> Status:
        """The lifecycle. Never raises; a failure is reported as ``failed``."""
        try:
            return self._core.status()
        except Exception as exc:
            logger.error("Petasos status failed: %s", exc)
            return Status("failed", True, str(exc) or type(exc).__name__)

    def session_tier(self, session_id: str) -> str | None:
        """The tier enforcement is using for ``session_id``, or ``None``."""
        try:
            return tier_of(self._core, session_id)
        except Exception:
            return None

    def close(self) -> None:
        """Stop background threads. Idempotent. Never raises."""
        try:
            self._core.close()
        except Exception:
            logger.exception("Petasos close failed")

    def _failed_call(self, call: ToolCall, checked: Checked) -> Decision:
        if self._core.fail_mode == "open":
            try:
                if self._core.phase is Phase.READY and self._core.engine is not None:
                    session_id = self._core.book.session_id(call.session, call.agent)
                    if _terminated(self._core, session_id):
                        return tier3_unavailable_block(
                            call.tool,
                            session_id,
                            logger=logger,
                            emit=self._core.emit,
                            ways_on=self._core.ways_on(session_id),
                        )
                decision = only_checked(self._core, call, checked, Allow())
                if isinstance(decision, Block):
                    return decision
                self._core.emit(
                    session_id=call.session,
                    tool=call.tool,
                    event_type="passed_unchecked",
                    param_scan_degraded=True,
                    reason="enforcer internal error; allowed by fail_mode open",
                )
                return Allow()
            except Exception:
                logger.exception("Petasos could not check the terminated-session floor")
        with contextlib.suppress(Exception):
            self._core.emit(
                session_id=call.session,
                tool=call.tool,
                event_type="quarantine",
                param_scan_degraded=True,
                reason="enforcer internal error",
            )
        return Block(format_content_block("degraded", call.tool or "tool", ()))
