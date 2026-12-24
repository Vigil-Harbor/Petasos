"""Per-enforcer counters, latches, and rate-limited operator logs.

Counter maps are capped; agent identities live only as long as their objects.
Dropping the oldest counter entry can repeat a line. It does not silence one.
The clocks come from the enforcer, so a test opens a window by advancing time.
"""

from __future__ import annotations

import collections
import re
import threading
import uuid
import weakref
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import logging

    from petasos.enforce.types import Clock

_MAX_SESSIONS = 10_000
_MAX_COLD_KEYS = 10_000
_MAX_INGEST_KEYS = 512
_INGEST_KEY_LEN = 64
_MAX_DEGRADED = 10_000
_MAX_EVAL_KEYS = 10_000
_MAX_NOTICED = 10_000
# The ids ``Book.session_id`` makes up for a call that names no conversation.
_MADE_UP = re.compile(r"desktop-[0-9a-f]{12}|anon-[0-9a-f]{8}")

_RECONFIGURED = "PETASOS_RECONFIGURED: live config.yaml change applied to the running session"


def is_made_up(session_id: str) -> bool:
    """True for an id that means nothing after this process, because Petasos made it."""
    return not session_id or _MADE_UP.fullmatch(session_id) is not None


class Cadence:
    """One rate-limited log clock."""

    def __init__(self, clock: Clock, interval: float) -> None:
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._last: float | None = None

    def due(self) -> bool:
        """True when the interval has elapsed, and this call consumes it."""
        now = self._clock.monotonic()
        with self._lock:
            if self._last is not None and now - self._last < self._interval:
                return False
            self._last = now
            return True


class KeyCadence:
    """A rate limit per key, capped by dropping the oldest key."""

    def __init__(self, clock: Clock, interval: float, cap: int) -> None:
        self._clock = clock
        self._interval = interval
        self._cap = cap
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}

    def due(self, key: str) -> bool:
        """True when ``key`` may log, and this call consumes that slot."""
        now = self._clock.monotonic()
        with self._lock:
            last = self._last.get(key)
            if last is not None and now - last < self._interval:
                return False
            self._last[key] = now
            if len(self._last) > self._cap:
                del self._last[next(iter(self._last))]
            return True


class NoticeCount:
    """How many different texts in one conversation carried a notice lately.

    Kept apart from the risk tracker, so that no decision can read it. A
    conversation holds at most as many texts as the limit.
    """

    def __init__(self, clock: Clock, cap: int) -> None:
        self._clock = clock
        self._cap = cap
        self._lock = threading.Lock()
        self._texts: dict[str, dict[str, float]] = {}
        self._told: dict[str, float] = {}

    def add(self, session: str, text_id: str, *, limit: int, window_s: float) -> int:
        """Count one text. The answer is ``limit`` when it is reached, once per window, or 0."""
        now = self._clock.monotonic()
        with self._lock:
            held = self._texts.pop(session, {})
            texts = {seen: at for seen, at in held.items() if now - at <= window_s}
            # Reading a text again counts once, from its latest reading.
            texts.pop(text_id, None)
            texts[text_id] = now
            while len(texts) > limit:
                del texts[next(iter(texts))]
            self._texts[session] = texts
            if len(self._texts) > self._cap:
                oldest = next(iter(self._texts))
                del self._texts[oldest]
                self._told.pop(oldest, None)
            told = self._told.get(session)
            if len(texts) < limit or (told is not None and now - told <= window_s):
                return 0
            self._told[session] = now
            return limit


class Book:
    """The counters and latches one enforcer keeps beside its pipeline."""

    def __init__(self, clock: Clock, interval: float, logger: logging.Logger) -> None:
        self._clock = clock
        self._logger = logger
        self._lock = threading.Lock()
        self.disarm = Cadence(clock, interval)
        self.reload_fail = Cadence(clock, interval)
        self.reconfigured = Cadence(clock, interval)
        self.cold_fail = Cadence(clock, interval)
        self.ingest_unscanned = KeyCadence(clock, interval, _MAX_SESSIONS)
        self.notices = NoticeCount(clock, _MAX_SESSIONS)
        self._bypass: dict[str, int] = {}
        self._agents: dict[int, tuple[weakref.ReferenceType[object], str]] = {}
        # Filled by weak-reference callbacks, which can run on any thread at any
        # allocation, including one that already holds ``_lock``. They only
        # append here; the entries are removed under the lock on the next lookup.
        self._dead: collections.deque[tuple[int, weakref.ReferenceType[object]]] = (
            collections.deque()
        )
        self._cold: dict[tuple[str, str], None] = {}
        self._cold_anon: set[str] = set()
        self._no_arm_guard = False
        self._no_arm_uncorrelated = False
        self._degraded_sessions: dict[str, None] = {}
        # ``None`` marks a key that more than one session asked under.
        self._degraded_pending: dict[tuple[str, str, str], str | None] = {}
        self._eval_logged: dict[str | None, None] = {}
        self._noticed: dict[tuple[str, str], None] = {}
        self._ingest_seen: dict[tuple[str, str], None] = {}
        self._ingest_excluded: set[str] = set()
        self._fallback: threading.local = threading.local()

    def session_id(self, task_id: str, agent: object | None) -> str:
        """Use a task id, a live weak-referenceable agent, or a fresh anonymous id.

        Opaque agents that cannot be weakly referenced are uncorrelated. Their
        addresses cannot safely identify a conversation after they are freed.
        """
        if task_id:
            return task_id
        if agent is not None:
            key = id(agent)
            with self._lock:
                self._drop_dead_agents()
                found = self._agents.get(key)
                if found is not None and found[0]() is agent:
                    return found[1]
                dead = self._dead

                def forget(reference: weakref.ReferenceType[object]) -> None:
                    dead.append((key, reference))

                try:
                    reference = weakref.ref(agent, forget)
                except TypeError:
                    # An opaque object gives us no lifetime notification. Never
                    # retain it or trust its reusable address as a conversation.
                    reference = None
                if reference is not None:
                    session = f"desktop-{uuid.uuid4().hex[:12]}"
                    self._agents[key] = (reference, session)
                    return session
            if self.claim_uncorrelated("uncorrelatable"):
                self._logger.warning(
                    "PETASOS_INGEST_UNCORRELATED cause=agent_not_weak_referenceable "
                    "-- session risk cannot be accumulated for this agent"
                )
        return f"anon-{uuid.uuid4().hex[:8]}"

    def _drop_dead_agents(self) -> None:
        """Remove entries whose agent has gone. The caller holds ``_lock``."""
        while True:
            try:
                key, reference = self._dead.popleft()
            except IndexError:
                return
            current = self._agents.get(key)
            if current is not None and current[0] is reference:
                del self._agents[key]

    def bump_bypass(self, session_id: str) -> int:
        """Count one disarmed call and return the session total."""
        with self._lock:
            count = self._bypass.get(session_id, 0) + 1
            self._bypass[session_id] = count
            if len(self._bypass) > _MAX_SESSIONS:
                del self._bypass[next(iter(self._bypass))]
            return count

    def claim_cold(self, session_id: str | None, event_type: str) -> bool:
        """Reserve one cold-start marker. True when this call won it."""
        with self._lock:
            if session_id is None:
                if event_type in self._cold_anon:
                    return False
                self._cold_anon.add(event_type)
                return True
            key = (session_id, event_type)
            if key in self._cold:
                return False
            self._cold[key] = None
            if len(self._cold) > _MAX_COLD_KEYS:
                self._cold.pop(next(iter(self._cold)), None)
            return True

    def release_cold(self, session_id: str | None, event_type: str) -> None:
        """Give a marker back after the spool write failed."""
        with self._lock:
            if session_id is None:
                self._cold_anon.discard(event_type)
                return
            self._cold.pop((session_id, event_type), None)

    def claim_uncorrelated(self, cause: str) -> bool:
        """True the first time ``cause`` is seen in this process."""
        with self._lock:
            if cause == "no_guard":
                if self._no_arm_guard:
                    return False
                self._no_arm_guard = True
                return True
            if self._no_arm_uncorrelated:
                return False
            self._no_arm_uncorrelated = True
            return True

    def note_ingest_skip(self, canon: str, kind: str, excluded: bool) -> bool:
        """True the first time this skip should be logged."""
        short = canon[:_INGEST_KEY_LEN]
        with self._lock:
            if kind == "excluded" and excluded:
                if short in self._ingest_excluded:
                    return False
                self._ingest_excluded.add(short)
                return True
            key = (short, kind)
            if key in self._ingest_seen:
                return False
            if len(self._ingest_seen) >= _MAX_INGEST_KEYS:
                del self._ingest_seen[next(iter(self._ingest_seen))]
            self._ingest_seen[key] = None
            return True

    def note_eval(self, key: str | None) -> bool:
        """True the first time this evaluation failure should be logged at error."""
        with self._lock:
            first = key not in self._eval_logged
            if first:
                self._eval_logged[key] = None
                if len(self._eval_logged) > _MAX_EVAL_KEYS:
                    self._eval_logged.pop(next(iter(self._eval_logged)), None)
            return first

    def set_noticed(self, key: tuple[str, str], noticed: bool) -> None:
        """Remember, or forget, that the agent is owed a notice about its own call."""
        with self._lock:
            self._noticed.pop(key, None)
            if noticed:
                self._noticed[key] = None
                if len(self._noticed) > _MAX_NOTICED:
                    del self._noticed[next(iter(self._noticed))]

    def take_noticed(self, key: tuple[str, str]) -> bool:
        """True once for a call :meth:`set_noticed` remembered."""
        with self._lock:
            if key not in self._noticed:
                return False
            del self._noticed[key]
            return True

    def degraded_recorded(self, session_id: str) -> bool:
        """True when a confirmed degraded approve already covers ``session_id``."""
        with self._lock:
            return session_id in self._degraded_sessions

    def note_degraded_pending(
        self,
        session_id: str,
        key: tuple[str, str, str] | None,
    ) -> None:
        """Remember a degraded approve until the host confirms it.

        Two helpers in one turn can carry the same call id. An answer does not
        say which of them it is for, so such a key covers neither.
        """
        if key is None:
            return
        with self._lock:
            owner = self._degraded_pending.get(key, session_id)
            self._degraded_pending[key] = session_id if owner == session_id else None
            if len(self._degraded_pending) > _MAX_DEGRADED:
                del self._degraded_pending[next(iter(self._degraded_pending))]

    def apply_degraded(
        self,
        key: tuple[str, str, str] | None,
        confirmed: bool,
    ) -> None:
        """Record the session when ``confirmed`` and it alone asked under ``key``."""
        if key is None:
            return
        with self._lock:
            session = self._degraded_pending.get(key)
            if session is None:
                return  # A shared key stays shared: its other answer is still to come.
            del self._degraded_pending[key]
            if confirmed:
                self._degraded_sessions[session] = None
                if len(self._degraded_sessions) > _MAX_DEGRADED:
                    del self._degraded_sessions[next(iter(self._degraded_sessions))]

    def log_reconfigured(self, logger: logging.Logger | None = None) -> None:
        """The live-change line, at most once per interval."""
        if self.reconfigured.due():
            (logger or self._logger).warning(_RECONFIGURED)

    def log_reload_failure(self, detail: str) -> None:
        """The keep-last-good line, at most once per interval."""
        if self.reload_fail.due():
            self._logger.warning("PETASOS_RELOAD_FAILED: %s; keeping last-good config", detail)

    def set_fallback(self, outcome: str | None) -> None:
        """Record the syntactic-scan outcome for this thread."""
        self._fallback.outcome = outcome

    def take_fallback(self) -> str | None:
        """Read and clear this thread's syntactic-scan outcome."""
        outcome = getattr(self._fallback, "outcome", None)
        self._fallback.outcome = None
        if isinstance(outcome, str):
            return outcome
        return None


Log = Callable[[str], None]
