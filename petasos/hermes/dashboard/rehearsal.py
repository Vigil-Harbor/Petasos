"""One input put to the enforcer the agent meets, held in memory and used once.

The answer is the enforcer's own, not a copy of its rules: its deadlines, its fail
mode, and what it puts above a tool result. Its events stay in this process and its
log lines are dropped, because a trial is not something the agent did.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from petasos.config.secrets import Secrets
from petasos.enforce import Enforcer, HostInfo, Limits, SettingsSnapshot, ToolCall
from petasos.enforce.runtime import AsyncBridge

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Coroutine, Mapping

    from petasos.enforce.decisions import Decision
    from petasos.model import PipelineResult, ScanFinding
    from petasos.scanners.registry import ScannerSpec
    from petasos.session.frequency import FrequencyTracker

_T = TypeVar("_T")

SESSION = "petasos-playground"

# Where the enforcer and what it runs write their log lines.
_LOGGERS = (
    "petasos.enforce",
    "petasos.session.guard",
    "petasos.pipeline",
    "petasos.session.alerting",
    "petasos.session.audit",
    "petasos.session.escalation",
    "petasos.session.frequency",
    "petasos.session.lineage",
)
_rehearsing: ContextVar[bool] = ContextVar("petasos_rehearsing", default=False)


def _outside_a_trial(record: logging.LogRecord) -> bool:
    # A traceback is a fault in Petasos, not a line about what an agent did.
    return not _rehearsing.get() or record.exc_info is not None


for _name in _LOGGERS:
    logging.getLogger(_name).addFilter(_outside_a_trial)


class CannotStart(ValueError):
    """The enforcer cannot be built from these settings, so nothing can be checked."""


class _Keeping(AsyncBridge):
    """The enforcer's own loops, keeping what its scan returned or that it ran out of time."""

    seen: Any = None
    late = False

    def run(
        self, work: Callable[[], Coroutine[Any, Any, _T]], until: float, began: threading.Event
    ) -> _T:
        try:
            self.seen = value = super().run(work, until, began)
        except TimeoutError:
            self.late = True
            raise
        return value

    def run_ingest(self, coro: Coroutine[Any, Any, _T], timeout: float) -> _T:
        try:
            self.seen = value = super().run_ingest(coro, timeout)
        except TimeoutError:
            self.late = True
            raise
        return value


@dataclass(frozen=True, slots=True)
class Rehearsed:
    """What the enforcer answered, and what its one scan saw.

    ``decision`` is for a tool call. ``returned`` is a tool result as the agent would
    get it. ``result`` is ``None`` when no text was scanned or the time ran out.
    ``kinds`` is every kind of guardrail change the call makes, in the order of the
    question a person gets. Its event names only the first.
    """

    decision: Decision | None
    returned: str | None
    findings: tuple[ScanFinding, ...]
    result: PipelineResult | None
    timed_out: bool
    events: tuple[Mapping[str, object], ...]
    tracker: FrequencyTracker
    kinds: tuple[str, ...] = ()


class _Events:
    def __init__(self) -> None:
        self.kept: list[Mapping[str, object]] = []

    def emit(self, event: Mapping[str, object]) -> bool:
        self.kept.append(event)
        return True


def _kinds(core: Any, seen: object) -> tuple[str, ...]:
    """What the question lists, or what the scan recognised when nobody is asked."""
    for open_asks in core.grants._asked.values():
        for kinds in open_asks.values():
            return tuple(kinds)
    first = getattr(seen, "guardrail_kind", None)
    also = (name for name, _target in getattr(seen, "guardrail_also", ()))
    return tuple(dict.fromkeys((first, *also))) if isinstance(first, str) else ()


def rehearse(
    resolved: Any,
    registry: tuple[ScannerSpec, ...],
    host: HostInfo,
    call: ToolCall,
    *,
    output: str | None = None,
    deadline: float | None = None,
    result_deadline: float | None = None,
) -> Rehearsed:
    """Ask a new enforcer about ``call``, or about ``output`` as what ``call`` returned.

    Blocks the calling thread. ``deadline`` replaces the enforcer's own limits.
    ``result_deadline`` is the host's shorter limit for a tool result, if it has one.
    """
    token = _rehearsing.set(True)
    events = _Events()
    enforcer = Enforcer(
        # Always on: a paused trial still says what Petasos does once it is resumed.
        lambda: SettingsSnapshot(True, resolved.config, Secrets(), 0, origin=resolved.origin),
        host=host,
        events=events,
        registry=registry,
        limits=Limits() if deadline is None else Limits(eval_timeout_s=deadline),
    )
    core = enforcer._core
    core.runtime = keeping = _Keeping()
    scans: list[PipelineResult] = []
    try:
        # Built here and now, so a slow build is not part of the check's own time.
        if not core.ensure() or core.engine is None:
            raise CannotStart(core.init_error or "the settings could not be used")
        engine = core.engine
        inspect = engine.pipeline.inspect

        async def keep(*args: Any, **kwargs: Any) -> PipelineResult:
            scans.append(await inspect(*args, **kwargs))
            return scans[-1]

        # The guard returns its findings but not the scan they came from.
        engine.pipeline.inspect = keep  # type: ignore[method-assign]
        # A trial is not an attempt to change the running agent.
        engine.pipeline.record_selfmod = lambda *_args: None  # type: ignore[method-assign]
        decision = returned = None
        if output is None:
            decision = enforcer.tool_call(call)
        else:
            limit = result_deadline if deadline is None else deadline
            returned = enforcer.tool_result(call, output, timeout=limit)
        result = scans[-1] if scans else getattr(keeping.seen, "head", None)
        late = keeping.late or (result is not None and "CancelledError" in result.errors)
        return Rehearsed(
            decision=decision,
            returned=returned,
            findings=() if late else tuple(getattr(keeping.seen, "findings", ())),
            result=None if late else result,
            timed_out=late,
            events=tuple(events.kept),
            tracker=engine.tracker,
            kinds=_kinds(core, keeping.seen),
        )
    finally:
        enforcer.close()
        _rehearsing.reset(token)
