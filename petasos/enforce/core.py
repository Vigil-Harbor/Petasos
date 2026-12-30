"""Lifecycle and settings for one enforcer.

The phase is ``starting``, ``ready``, or ``failed``. The armed switch is
applied on top when a caller asks for status. Initialisation reads the
settings source, then waits on the gate if a test held it, then builds the
pipeline. A call that arrives early uses the fail mode from the latest
readable snapshot.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from enum import Enum
from typing import TYPE_CHECKING, Any

from petasos.config.sections import PetasosConfig
from petasos.enforce.approvals import redact_display_text
from petasos.enforce.book import Book, is_made_up
from petasos.enforce.engine import (
    Engine,
    apply_snapshot,
    build_engine,
    link_helper,
    syntactic_scanner,
    validate_snapshot,
)
from petasos.enforce.events import EventSpool
from petasos.enforce.guardrail import Grants, record_applied_settings
from petasos.enforce.replays import Replays
from petasos.enforce.runtime import AsyncBridge
from petasos.enforce.sending import sending_tools
from petasos.enforce.stops import KeptStops
from petasos.enforce.types import (
    Clock,
    EvaluationFault,
    EventSink,
    HostInfo,
    InitGate,
    Limits,
    SettingsSnapshot,
    SettingsSource,
    Status,
    SystemClock,
)
from petasos.guard.guardrail import CheckFailures
from petasos.limits import MAX_PARAM_TEXT_LEN
from petasos.scanners.registry import REGISTRY, ScannerSpec

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from petasos.config.sections import RulesConfig
    from petasos.model import Scanner

logger = logging.getLogger("petasos.enforce")

_UNSET = object()
_DEFAULT_FAIL = "degraded"
_MAX_EARLY_LINKS = 10_000


class Phase(Enum):
    """Initialisation, without the armed switch."""

    STARTING = "starting"
    READY = "ready"
    FAILED = "failed"


class _DropSink:
    """A sink that accepts events and stores nothing."""

    def emit(self, event: object) -> bool:
        del event
        return False


class Core:
    """The mutable state of one enforcer. Not safe to construct twice for one host."""

    def __init__(
        self,
        source: SettingsSource,
        *,
        host: HostInfo,
        events: EventSink | None,
        clock: Clock | None,
        scanners: Sequence[Scanner],
        registry: tuple[ScannerSpec, ...] | None,
        limits: Limits | None,
        init: InitGate | None,
        evaluation: EvaluationFault | None,
        spool_path: str | None,
        stops_path: str | None = None,
    ) -> None:
        self.source = source
        self.host = host
        self.clock = clock if clock is not None else SystemClock()
        self.limits = limits if limits is not None else Limits()
        self._init_wait_override = limits.init_wait_s if limits is not None else None
        self.scanners = tuple(scanners)
        self.registry = registry if registry is not None else REGISTRY
        self.gate = init
        self.fault = evaluation if evaluation is not None else EvaluationFault()
        self.runtime = AsyncBridge()
        self.book = Book(self.clock, self.limits.log_every_s, logger)
        self.grants = Grants()
        self.replays = Replays(self.clock)
        self.check_failures = CheckFailures()
        self.phase = Phase.STARTING
        self.init_error: str | None = None
        self.engine: Engine | None = None
        # Helpers that started, or stopped (no parent), before there was an engine.
        self._early_links: deque[tuple[str, str | None]] = deque(maxlen=_MAX_EARLY_LINKS)
        self._links_lock = threading.Lock()
        self.armed = True
        self._applied_armed = True
        self.fail_mode = _DEFAULT_FAIL
        self._token: object = _UNSET
        self._rejected_token: object = _UNSET
        self._pending: SettingsSnapshot | None = None
        self._secret_invalid = False
        self._rejection: str | None = None
        # Whether the last look at the settings failed. The good tree before it stays.
        self._unread = False
        self._init_done = threading.Event()
        self._init_lock = threading.Lock()
        self._deadline: float | None = None
        self._wait_expired = False
        self._started = False
        self._building = False
        self._closed = False
        self._thread: threading.Thread | None = None
        self._fallback: Scanner | None = None
        self._fallback_lock = threading.Lock()
        self._settings_lock = threading.RLock()
        self._sink = events
        self._spool: EventSpool | None = None
        self._spool_path = spool_path
        if events is None and spool_path is not None:
            self._spool = EventSpool(spool_path)
            self._sink = self._spool
        # The stops that outlast this process. Without a path they are only in memory.
        self.stops = KeptStops(stops_path, now=self.clock.time) if stops_path is not None else None
        self._stops_lock = threading.Lock()

    def start(self) -> None:
        """Begin initialisation on a background thread and return."""
        with self._init_lock:
            if self._started or self._closed:
                return
            self._started = True
            if self._building or self.phase is not Phase.STARTING:
                return
            self._observe(announce=False)
            self._thread = threading.Thread(
                target=self._initialise, name="petasos-init", daemon=True
            )
            self._thread.start()

    def settle(self, timeout: float) -> bool:
        """Wait until initialisation has left ``starting``. True when it has."""
        return self._init_done.wait(timeout)

    def close(self) -> None:
        """Stop the loops and unblock initialisation. A second call does nothing."""
        with self._init_lock:
            if self._closed:
                return
            self._closed = True
        if self.gate is not None:
            self.gate.fail("closed")
        self._init_done.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self.runtime.close()

    def status(self) -> Status:
        """The lifecycle a caller should display."""
        self.observe(announce=False)
        if self._closed:
            return Status("failed", self.armed, "closed")
        if not self.armed:
            return Status("disarmed", False, None)
        if self.phase is Phase.READY:
            return Status("ready", True, None)
        if self.phase is Phase.FAILED:
            return Status("failed", True, self.init_error)
        return Status("starting", True, None)

    def ensure(self) -> bool:
        """True when the pipeline is live. Waits at most one cold-start budget."""
        if self.phase is Phase.READY and self.engine is not None:
            return True
        if self.phase is Phase.FAILED:
            return False
        if not self._started:
            self._initialise()
            return self.phase is Phase.READY and self.engine is not None
        if self.gate is not None and self.gate.skip_wait:
            return False
        if self._wait_expired:
            return False
        now = self.clock.monotonic()
        with self._init_lock:
            deadline = self._deadline
            if deadline is None:
                deadline = now + self._budget()
                self._deadline = deadline
        remaining = deadline - now
        if remaining > 0:
            self._init_done.wait(remaining)
        if self.phase is Phase.STARTING:
            self._wait_expired = True
        return self.phase is Phase.READY and self.engine is not None

    def observe(self, *, announce: bool) -> None:
        """Re-read settings. ``announce`` logs a live change after the pipeline exists."""
        with self._settings_lock:
            self._observe(announce=announce)

    def emit(self, **kwargs: Any) -> bool:
        """Write one enforcement event. Never raises."""
        try:
            reason = kwargs.get("reason", "")
            if not isinstance(reason, str):
                reason = str(reason)
            safe, status = redact_display_text(
                reason, 200, redact=self.host.redactor, max_len=MAX_PARAM_TEXT_LEN
            )
            if status == "unchanged":
                # The caller may have redacted the text already.
                status = kwargs.get("redaction", status)
            event: dict[str, Any] = {
                "armed": kwargs.get("armed", True),
                "bypassed_count": kwargs.get("bypassed_count"),
                "credential_redaction": status,
                "direction": "tool_call",
                "event_type": kwargs.get("event_type", ""),
                "param_scan_degraded": bool(kwargs.get("param_scan_degraded", False)),
                "reason": safe,
                "rule_id": kwargs.get("rule_id"),
                "session_id": kwargs.get("session_id", ""),
                "severity": kwargs.get("severity"),
                "tier": kwargs.get("tier"),
                "tool": kwargs.get("tool", ""),
            }
            if kwargs.get("event_type") == "ingest_flagged":
                event["score"] = kwargs["score"]
            if kwargs.get("event_type") == "deferred":
                event["score"] = kwargs.get("score")
            if kwargs.get("event_type") == "deferred" and "deferred_to" in kwargs:
                event["deferred_to"] = kwargs["deferred_to"]
            for name in ("decision", "kind", "scan_id", "attempt"):
                if name in kwargs:
                    event[name] = kwargs[name]
            if kwargs.get("host_refuses") is True:
                event["host_refuses"] = True
            # The host's ids for the call, when it supplied them, tie an attempt
            # to its own decision.
            for name in ("tool_call_id", "turn_id"):
                value = kwargs.get(name)
                if isinstance(value, str) and value:
                    event[name] = value
            sink = self._sink
            if sink is None:
                return False
            return bool(sink.emit(event))
        except Exception:
            return False

    def reject_settings(self, detail: str) -> None:
        """Log settings that were not applied, and record each distinct failure once.

        The log line repeats on its interval while the settings stay wrong. The
        event does not, until usable settings have been read again.
        """
        self._unread = True
        self.book.log_reload_failure(detail)
        self._record_rejection(detail)

    def _record_rejection(self, detail: str) -> None:
        if detail != self._rejection and self.emit(
            event_type="settings_rejected",
            armed=self.armed,
            reason=f"settings not applied: {detail}",
        ):
            self._rejection = detail

    def is_sending(self, tool_name: str, args: Mapping[str, object]) -> bool:
        """True for a call that sends data out, before the pipeline exists too."""
        if self.engine is not None:
            return self.engine.egress.covers(tool_name, args)
        snap = self._pending
        config = snap.config if snap is not None else None
        egress = (config or PetasosConfig()).egress
        return sending_tools(egress, self.host.sends).covers(tool_name, args)

    def fallback_scanner(self) -> Scanner:
        """The syntactic scanner used before the pipeline exists."""
        with self._fallback_lock:
            if self._fallback is None:
                self._fallback = syntactic_scanner()
            return self._fallback

    def rules(self) -> RulesConfig | None:
        """The rule settings in use. Before there is an engine, those last read, or
        ``None`` when the last look at the settings failed."""
        if self.engine is not None:
            return self.engine.config.rules
        snap = self._pending
        if self._unread or snap is None or snap.config is None:
            return None
        return snap.config.rules

    def _budget(self) -> float:
        value = self._init_wait_override
        if value is None:
            snap = self._pending
            value = (
                snap.config.startup.wait_seconds
                if snap is not None and snap.error is None and snap.config is not None
                else 2.0
            )
        if value <= 0:
            return 2.0
        return min(60.0, max(0.05, value))

    def _initialise(self) -> None:
        owns_build = False
        try:
            with self._init_lock:
                if self.phase is not Phase.STARTING or self._closed or self._building:
                    return
                self._building = True
                owns_build = True
            error: str | None = None
            if self.gate is not None:
                error = self.gate.wait()
            if self._closed:
                return
            if error:
                self.init_error = error or "initialization failed"
                self.phase = Phase.FAILED
                logger.error("Petasos initialization failed: %s", self.init_error)
                return
            snap = self._pending if self._pending is not None else self._read()
            if snap is not None:
                self._secret_invalid = snap.secret_invalid
            config, secrets = self._materialise(snap)
            # Before the build, so the record of a build that fails is signed too.
            self._install_secret(secrets)
            if snap is not None and snap.error is None:
                self._token = snap.token
                self.armed = snap.armed
                self._applied_armed = snap.armed
            engine = build_engine(
                config,
                secrets,
                host=self.host,
                clock=self.clock,
                scanners=self.scanners,
                registry=self.registry,
                logger=logger,
                secret_invalid=self._secret_invalid,
                origin=snap.origin if snap is not None and snap.error is None else None,
                check_failures=self.check_failures,
                on_stop=self._keep_stop,
            )
            self.sync_stops()
            with self._links_lock:
                for child, parent in self._early_links:
                    link_helper(engine, child, parent, self.stops)
                self._early_links.clear()
                self.engine = engine
            self._restore_stops(engine)
            self.fail_mode = engine.fail_mode()
            self.phase = Phase.READY
        except Exception as exc:
            self.init_error = str(exc) or type(exc).__name__
            self.phase = Phase.FAILED
            logger.error("Petasos initialization failed: %s", exc, exc_info=True)
            if isinstance(exc, ValueError) and self.engine is None:
                # Each value was read, but together they do not build a pipeline.
                self._record_rejection(f"startup failed: {exc}")
        finally:
            if owns_build:
                self._init_done.set()

    def _restore_stops(self, engine: Engine) -> None:
        if self.stops is None:
            return
        self.stops.trim(engine.config.sessions.max_tombstones)
        self.sync_stops()
        with self._stops_lock:
            for key in self.stops.stopped():
                engine.tracker.stop(key)

    def sync_stops(self) -> None:
        """Apply the stops and lifts that others wrote to the file. Never raises."""
        if self.stops is None:
            return
        try:
            with self._stops_lock:
                stopped, lifted, problem = self.stops.refresh()
                if self.engine is not None:
                    for key in stopped:
                        self.engine.tracker.stop(key)
                    for key in lifted:
                        self.engine.tracker.force_reset(key)
            if problem is not None:
                self._note_stops_problem(problem)
        except Exception:
            logger.exception("Petasos could not read the stops that were kept")

    def _keep_stop(self, session_id: str) -> None:
        """Write a new stop to the file. The tracker calls this with its lock held."""
        engine = self.engine
        if self.stops is None or is_made_up(session_id):
            return
        lineage = engine.lineage if engine is not None else None
        # A helper ends with this process, so its stop need not outlast it.
        if lineage is None or not lineage.ancestors(session_id):
            self.keep_stop(session_id)

    def keep_stop(self, session_id: str) -> None:
        """Write a stop to the file, or record that it could not be."""
        problem = self.stops.add(session_id) if self.stops is not None else None
        if problem is not None:
            self._note_stops_problem(problem, session_id)

    def _note_stops_problem(self, problem: str, session_id: str = "") -> None:
        logger.warning("PETASOS_STOPS_PROBLEM session=%s: %s", session_id, problem)
        self.emit(event_type="stops_problem", session_id=session_id, reason=problem)

    def kept_stop(self, session_id: str, host_session: str | None) -> str | None:
        """The kept stop covering this conversation, host session, or a helper's ancestor."""
        if self.stops is None:
            return None
        self.sync_stops()
        found = self.stops.find(session_id, host_session)
        if found is not None:
            return found
        lineage = self.engine.lineage if self.engine is not None else None
        if lineage is not None:
            for ancestor in lineage.ancestors(session_id):
                found = self.stops.find(ancestor)
                if found is not None:
                    return found
        return None

    def ways_on(self, session_id: str) -> str:
        """What a person can do about a stopped conversation, or ``""`` when no stop is kept.

        The model reads this, so it names no conversation and no folder.
        """
        if self.stops is None:
            return ""
        lift = ""
        if self.host.stops_command and self.stops.find(session_id) is not None:
            lift = f", or lift this stop with `{self.host.stops_command}` in a terminal"
        return f" A person can go on in a new conversation{lift}."

    def link_helper(self, child: str, parent: str | None) -> None:
        """Link ``child`` to ``parent``, or end its link. Held until there is an engine."""
        self.sync_stops()
        with self._links_lock:
            if self.engine is None:
                self._early_links.append((child, parent))
                return
            engine = self.engine
        link_helper(engine, child, parent, self.stops)

    def _observe(self, *, announce: bool) -> None:
        if self._closed:
            return
        snap = self._read()
        if snap is None:
            return
        if snap.token == self._rejected_token:
            return
        if snap.error or snap.config is None:
            self.reject_settings(snap.error or "build failed")
            return
        engine = self.engine
        pending = self._pending
        if (
            engine is not None
            and self.phase is Phase.READY
            and snap.token != self._token
            and (pending is None or snap.token != pending.token)
        ):
            try:
                validate_snapshot(engine, snap.config)
            except Exception as exc:
                self.reject_settings(f"apply failed: {exc}")
                return
        # Preserve the switch observation used by the disarmed/cold paths.
        # The config tree is only applied by the announcing call or refresh.
        before_armed = self.armed
        self.armed = snap.armed
        self.fail_mode = snap.config.fail_mode
        self._pending = snap
        self._rejection = None
        self._unread = False
        if engine is not None and self.phase is Phase.READY and before_armed != snap.armed:
            record_applied_settings(self, engine.config, before_armed=before_armed)
        if announce:
            self.apply_pending(announce=True)

    def apply_pending(self, *, announce: bool, wait: float = 0.0) -> None:
        """Apply the observed tree at the existing live-call or refresh boundary."""
        snap = self._pending
        engine = self.engine
        if (
            snap is None
            or snap.config is None
            or snap.error
            or engine is None
            or self.phase is not Phase.READY
            or snap.token == self._token
        ):
            return
        if not self.runtime.inspect.acquire(timeout=wait):
            # A scan was still running. The settings are valid and stay pending,
            # so the next call applies them. Only a failed apply is a rejection.
            self.book.log_reload_failure("apply delayed: a scan was still running")
            return
        try:
            before = engine.config
            apply_snapshot(engine, snap.config, snap.secrets, logger, origin=snap.origin)
            self.armed = snap.armed
            self._pending = snap
            self._token = snap.token
            self._applied_armed = snap.armed
            self.fail_mode = engine.fail_mode()
            record_applied_settings(self, before)
            self._install_secret(engine.secrets)
        except Exception as exc:
            self._rejected_token = snap.token
            self.armed = self._applied_armed
            self.fail_mode = engine.fail_mode()
            self.reject_settings(f"apply failed: {exc}")
            return
        finally:
            self.runtime.inspect.release()
        if announce:
            self.book.log_reconfigured()

    def _read(self) -> SettingsSnapshot | None:
        try:
            snap = self.source()
        except Exception as exc:
            self.reject_settings(f"build failed: {exc}")
            return None
        if not isinstance(snap, SettingsSnapshot):
            self.reject_settings("build failed: settings source returned an unexpected value")
            return None
        return snap

    def _materialise(self, snap: SettingsSnapshot | None) -> tuple[PetasosConfig, Any]:
        from petasos.config.secrets import Secrets

        if snap is None or snap.error or snap.config is None:
            detail = None if snap is None or snap.error is None else snap.error
            if detail:
                logger.error("PetasosConfig validation failed: %s. Using defaults", detail)
            return PetasosConfig(), Secrets()
        return snap.config, snap.secrets

    def _install_secret(self, secrets: Any) -> None:
        secret = getattr(secrets, "session_secret", None)
        if self._spool is not None:
            try:
                self._spool.set_secret(secret if isinstance(secret, bytes) else None)
            except Exception as exc:
                logger.warning(
                    "PETASOS_INTEGRITY spool-key install failed: %s - integrity off", exc
                )
