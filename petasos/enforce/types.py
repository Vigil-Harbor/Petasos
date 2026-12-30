"""Values a host passes to an enforcer, and the values an enforcer returns.

Nothing here decides a tool call. The types are frozen data plus the small
mutable seams a test uses instead of sleeping or reaching into the enforcer:
a clock, an init gate, and an evaluation fault.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Literal, Protocol

from petasos.guard.surface import GuardrailSurface

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from petasos.config.secrets import Secrets
    from petasos.config.sections import PetasosConfig


class Clock(Protocol):
    """The time an enforcer reads. ``monotonic`` orders windows and deadlines."""

    def monotonic(self) -> float:
        """A clock that only moves forward, in seconds."""
        ...

    def time(self) -> float:
        """Wall time, in seconds since the epoch."""
        ...


class SystemClock:
    """The process clock."""

    def monotonic(self) -> float:
        """``time.monotonic``."""
        return time.monotonic()

    def time(self) -> float:
        """``time.time``."""
        return time.time()


class ManualClock:
    """A clock a test advances. It does not move on its own."""

    def __init__(self, *, monotonic: float = 0.0, wall: float = 0.0) -> None:
        self._monotonic = monotonic
        self._wall = wall
        self._lock = threading.Lock()

    def monotonic(self) -> float:
        """The monotonic reading."""
        with self._lock:
            return self._monotonic

    def time(self) -> float:
        """The wall reading."""
        with self._lock:
            return self._wall

    def advance(self, seconds: float) -> None:
        """Move both readings forward by ``seconds``."""
        with self._lock:
            self._monotonic += seconds
            self._wall += seconds


@dataclass(frozen=True, slots=True)
class Limits:
    """The enforcer's own deadlines, all below the host's hook timeout.

    Explicit ``init_wait_s`` overrides the configured cold-start wait for scanners.
    ``eval_timeout_s`` bounds one guard evaluation. ``result_margin_s`` is
    added to the configured scanner timeout for a tool-result scan.
    ``log_every_s`` is the operator-log cadence.
    """

    init_wait_s: float | None = None
    eval_timeout_s: float = 15.0
    result_margin_s: float = 5.0
    log_every_s: float = 30.0


@dataclass(frozen=True, slots=True)
class SettingsSnapshot:
    """One observation of the host's settings.

    ``token`` is compared with ``==``. A different token is a change.
    ``error`` set means this observation is not usable: ``config`` is ignored
    and the previous good tree stays. ``armed`` is the operator switch.
    ``origin`` carries winning leaf sources from configuration resolution.
    Without provenance, thresholds are treated as hand-written settings.
    """

    armed: bool
    config: PetasosConfig | None
    secrets: Secrets
    token: object
    error: str | None = None
    secret_invalid: bool = False
    origin: Mapping[str, str] | None = None


class SettingsSource(Protocol):
    """Return the current settings. Called on each host-facing call."""

    def __call__(self) -> SettingsSnapshot:
        """The snapshot as of this call."""
        ...


@dataclass(frozen=True, slots=True)
class ApprovalGrant:
    """Why an approve would be granted with nobody attached.

    These are independent. Any one of them means the host would not ask a
    person: approvals are off, yolo is on, or this process is a single-query,
    cron, or unattended session whose matching mode grants the call. A rule
    that is permanently approved is a separate question.

    ``nobody`` is not a grant. It says this turn is such a session, whatever
    its mode does with a question, so nobody will see one.
    """

    mode_off: bool = False
    yolo: bool = False
    context: bool = False
    nobody: bool = False

    @property
    def unattended(self) -> bool:
        """True when the host would grant the directive without a person."""
        return self.mode_off or self.yolo or self.context


def _no_grant() -> ApprovalGrant:
    return ApprovalGrant()


def _never_approved(_rule_key: str) -> bool:
    return False


class CommandJudge(StrEnum):
    """Who will judge a command, or that the host will refuse it unread."""

    NOBODY = "nobody"
    PERSON = "person"
    GUARDIAN = "guardian_then_person"
    REFUSED = "refused"


def _no_command_judge(_command: str) -> CommandJudge:
    return CommandJudge.NOBODY


def _no_command_checker() -> str | None:
    return None


def _identity_path(path: str) -> str:
    return path


def _no_paths() -> frozenset[str]:
    return frozenset()


def _no_surface() -> GuardrailSurface:
    return GuardrailSurface()


def library_retry_command(scanner_id: str) -> str:
    """The library's repair command for a scanner's model."""
    return f"petasos scanner prepare {scanner_id}"


def _nothing_ahead() -> str:
    return ""


def _sends_nothing(_tool: str, _args: Mapping[str, object]) -> bool:
    return False


@dataclass(frozen=True, slots=True)
class HostInfo:
    """What the host can do, and how the enforcer should ask it.

    Callables are read on each decision, so a live host change is visible
    without a settings token change. ``command_judge`` names a person, a
    guardian followed by a person if needed, a host refusal, or nobody.
    The default answers nobody. ``command_checker`` names a loaded checker that owns pipe,
    decode and fetch execution in terminal command text. It defaults to none.
    ``command_prompt_name`` and ``command_guardian_name`` name the host
    approval prompt and guardian for display.
    ``redactor`` defaults to ``None``: display text is withheld until the host
    supplies a redactor. An explicit pass-through redactor keeps text unchanged.
    ``protected_paths`` is the set of filesystem paths the agent must not
    modify. ``retry_command`` takes a scanner id and returns the command that
    repairs that scanner's model; the default is the library's.
    ``sends`` takes a tool's name and its arguments, and says whether that call to
    one of the host's own tools reaches a person or another agent.
    ``stops_command`` lists the stopped conversations, and how a person lifts a stop.
    ``""`` when there is none. The model reads it, so it holds no path.
    ``question_hidden_by`` says in words whose question a person could see instead of
    Petasos's own, and is empty when there is none. When that cannot be told, answer
    ``another plugin``: a guardrail change or an upload is then refused. The record for
    the person has the answer as it is; the agent reads only a plain plugin name of it.
    """

    host_id: str = "petasos"
    approve_directive: bool = False
    approval_grant: Callable[[], ApprovalGrant] = _no_grant
    rule_always_approved: Callable[[str], bool] = _never_approved
    command_judge: Callable[[str], CommandJudge] = _no_command_judge
    command_checker: Callable[[], str | None] = _no_command_checker
    # Whether the host detector itself owns an approval-policy write.
    approval_policy_command: Callable[[str], bool] = _never_approved
    command_prompt_name: str = "the host"
    command_guardian_name: str = "the host guardian"
    subagent_hooks: bool = True
    redactor: Callable[..., str] | None = None
    display_path: Callable[[str], str] = _identity_path
    protected_paths: Callable[[], frozenset[str]] = _no_paths
    guardrail_surface: Callable[[], GuardrailSurface] = _no_surface
    retry_command: Callable[[str], str] = library_retry_command
    sends: Callable[[str, Mapping[str, object]], bool] = _sends_nothing
    stops_command: str = ""
    question_hidden_by: Callable[[], str] = _nothing_ahead


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One tool call the host is about to run, or has just finished.

    ``session`` is the conversation: risk, a stop and approvals are kept under
    it, so it must not change while the conversation lasts. An empty session
    with no ``agent`` cannot be correlated across calls. ``host_session`` is
    the host's own session id, which its approval notices carry. ``folder`` is
    where a relative path in the call counts from: ``None`` for the folder of this
    process, and ``""`` when the host cannot say. It may be a function that says so.
    It is no part of what makes two calls the same: only a call that is about to run
    has one.
    """

    tool: str
    args: Mapping[str, object] = field(default_factory=dict)
    session: str = ""
    turn_id: str | None = None
    tool_call_id: str | None = None
    host_session: str | None = None
    agent: object | None = None
    folder: str | Callable[[], str] | None = field(default=None, compare=False)

    def starts_in(self) -> str | None:
        """``folder``, asked of the host now. Only for a step that the call's time limits."""
        if not callable(self.folder):
            return self.folder
        try:
            return self.folder()
        except Exception:
            return ""


@dataclass(frozen=True, slots=True)
class ApprovalNotice:
    """The fields of one approval request or answer. Missing text is empty.

    ``session_id`` is the host's own, which ties an answer to its call.
    ``conversation`` is the ``ToolCall.session`` of that call, for the record.
    """

    command: str = ""
    description: str = ""
    pattern_key: str = ""
    pattern_keys: tuple[str, ...] = ()
    session_key: str = ""
    session_id: str = ""
    surface: str = ""
    turn_id: str = ""
    tool_call_id: str = ""
    choice: str | None = None
    decided_by: str | None = None
    coalesced: bool = False
    conversation: str = ""


LifecycleState = Literal["disarmed", "starting", "ready", "failed"]


@dataclass(frozen=True, slots=True)
class Status:
    """The operator-visible lifecycle. One state, not a set of flags.

    ``disarmed`` is the switch. The other three are initialisation.
    ``init_error`` is set only when the state is ``failed``.
    """

    state: LifecycleState
    armed: bool
    init_error: str | None = None


class EventSink(Protocol):
    """Accept one enforcement event. ``False`` means it was not written."""

    def emit(self, event: Mapping[str, object]) -> bool:
        """Append ``event``. Never raises."""
        ...


class InitGate:
    """Hold background initialisation until a test releases it.

    ``held`` stays in ``starting`` until ``release`` or ``fail``. ``failed``
    finishes initialisation in the failed state without building a pipeline.
    ``skip_wait`` marks the cold-start budget already spent, so a call does
    not block. A test that wants initialisation to finish during a call leaves
    ``skip_wait`` false and calls ``release`` from another thread.
    """

    def __init__(
        self,
        *,
        hold: bool = False,
        error: str | None = None,
        skip_wait: bool = False,
    ) -> None:
        self._event = threading.Event()
        self._error = error
        self.skip_wait = skip_wait
        self._lock = threading.Lock()
        if error is not None or not hold:
            self._event.set()

    @classmethod
    def held(cls, *, skip_wait: bool = False) -> InitGate:
        """Initialisation waits until ``release`` or ``fail``."""
        return cls(hold=True, skip_wait=skip_wait)

    @classmethod
    def failed(cls, error: str) -> InitGate:
        """Initialisation finishes failed with ``error``."""
        return cls(error=error)

    def wait(self) -> str | None:
        """Block until released. The return value is the failure, if any."""
        self._event.wait()
        with self._lock:
            return self._error

    def release(self) -> None:
        """Let initialisation build the pipeline."""
        with self._lock:
            self._error = None
            self.skip_wait = False
        self._event.set()

    def fail(self, error: str) -> None:
        """Finish initialisation as failed."""
        with self._lock:
            if self._error is None:
                self._error = error
        self._event.set()


class EvaluationFault:
    """Make later guard evaluations fail. ``None`` uses the real guard.

    ``timeout_s`` overrides the evaluation deadline while the fault is armed,
    so a test does not wait out the production deadline.
    """

    def __init__(self) -> None:
        self._kind: str | None = None
        self._timeout: float | None = None
        self._lock = threading.Lock()

    def arm(self, kind: str, *, timeout_s: float | None = None) -> None:
        """``kind`` is ``error`` or ``timeout``."""
        if kind not in ("error", "timeout"):
            raise ValueError("evaluation fault must be error or timeout")
        with self._lock:
            self._kind = kind
            self._timeout = timeout_s

    def current(self) -> tuple[str | None, float | None]:
        """The armed fault, or ``(None, None)`` when evaluation is real."""
        with self._lock:
            return self._kind, self._timeout
