"""The conversations Petasos stopped, in a file that outlasts the process.

One JSON line for each stop and each lift, with the conversation's id and the
time, and the host's session id when that is another one: the host can lose the
way from a session to its conversation, and the stop must hold all the same. A
line holds no text, no rule and no score. Lines are only added, so two
processes on one file do not undo each other. The last line about a
conversation is the one that counts.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger("petasos.enforce")

STOPPED: Final = "stopped"
LIFTED: Final = "lifted"
State = Literal["stopped", "lifted"]
_MAX_SESSIONS = 10_000


@dataclass(frozen=True, slots=True)
class StopLine:
    """What the file last says about one conversation. ``at`` is wall-clock time."""

    state: State
    at: float
    by: str = ""
    session: str = ""


@dataclass(frozen=True, slots=True)
class StopFile:
    """The file as read: the last line for each conversation, oldest first."""

    last: dict[str, StopLine]
    skipped: int = 0
    lines: int = 0

    @property
    def stopped(self) -> dict[str, StopLine]:
        """The conversations that are stopped now, oldest first."""
        return {key: line for key, line in self.last.items() if line.state == STOPPED}


def _parse(raw: bytes) -> tuple[str, StopLine] | None:
    try:
        found = json.loads(raw)
        key, state, at = found["id"], found["state"], found["at"]
        by, session = found.get("by", ""), found.get("session", "")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    if not isinstance(key, str) or not key or state not in (STOPPED, LIFTED):
        return None
    if isinstance(at, bool) or not isinstance(at, int | float) or not math.isfinite(at):
        return None
    by, session = (text if isinstance(text, str) else "" for text in (by, session))
    return key, StopLine(state, float(at), by, session)


def read_stops(path: str) -> StopFile:
    """Read ``path``. A missing file holds no stops. Raises ``OSError`` for any other failure."""
    try:
        with open(path, "rb") as handle:
            raw_lines = [line for line in handle.read().split(b"\n") if line.strip()]
    except FileNotFoundError:
        return StopFile({})
    last: dict[str, StopLine] = {}
    skipped = 0
    for raw in raw_lines:
        parsed = _parse(raw)
        if parsed is None:
            skipped += 1
            continue
        key, line = parsed
        last.pop(key, None)
        last[key] = line
    return StopFile(last, skipped, len(raw_lines))


def _line(key: str, line: StopLine) -> bytes:
    fields: dict[str, object] = {"id": key, "state": line.state, "at": line.at}
    if line.by:
        fields["by"] = line.by
    if line.session:
        fields["session"] = line.session
    return json.dumps(fields).encode("ascii") + b"\n"


def add_stop_line(path: str, key: str, line: StopLine) -> None:
    """Add one line to ``path``. Raises ``OSError`` when it cannot be written."""
    text = _line(key, line)
    with open(path, "a+b") as handle:
        if handle.seek(0, os.SEEK_END):
            handle.seek(-1, os.SEEK_END)
            # A line that was cut off must not swallow this one.
            if handle.read(1) != b"\n":
                text = b"\n" + text
        handle.write(text)


def _trim(path: str, found: StopFile, size: int, cap: int) -> None:
    """Rewrite ``path`` with the newest ``cap`` conversations. Keeps the file on any failure."""
    temporary = f"{path}.{os.getpid()}.tmp"
    try:
        with open(temporary, "wb") as handle:
            for key, line in list(found.last.items())[-cap:]:
                handle.write(_line(key, line))
        # Another process added a line since the read: leave it for the next start.
        if os.path.getsize(path) == size:
            os.replace(temporary, path)
        else:
            os.unlink(temporary)
    except OSError as exc:
        logger.warning("PETASOS_STOPS_TRIM_FAILED: %s", exc)


class KeptStops:
    """One process's view of the file. Safe to use from several threads.

    :meth:`refresh` reports what other processes, and the ``stops lift``
    command, added since the last look. Only a ``lifted`` line lifts a stop: a
    file that was removed or cut short does not.
    """

    def __init__(self, path: str, *, now: Callable[[], float]) -> None:
        self.path = path
        self._now = now
        self._lock = threading.Lock()
        self._seen: tuple[int, int, int] | None = None
        self._last: dict[str, StopLine] = {}
        # The conversation each session id in the file belongs to.
        self._sessions: dict[str, str] = {}
        # The session of each conversation that goes by another id, newest last.
        self._current: OrderedDict[str, str] = OrderedDict()
        self._reported: str | None = None

    def trim(self, cap: int) -> None:
        """Cut a file with more than ``cap`` lines to the newest ``cap`` conversations."""
        with self._lock:
            try:
                size = os.path.getsize(self.path)
                found = read_stops(self.path)
            except OSError:
                return  # ``refresh`` reports a file that is there and cannot be read.
            if found.lines > cap:
                _trim(self.path, found, size, cap)

    def refresh(self) -> tuple[list[str], list[str], str | None]:
        """Conversations newly stopped, those lifted, and a problem not reported yet."""
        with self._lock:
            try:
                stat = os.stat(self.path)
                now = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                if now == self._seen:
                    return [], [], None
                found = read_stops(self.path)
            except FileNotFoundError:
                self._seen = None
                return [], [], None
            except OSError as exc:
                self._seen = None
                return [], [], self._problem(f"The file of stops cannot be read: {exc.strerror}")
            self._seen = now
            stopped = [k for k in found.stopped if not self._is_stopped(k)]
            lifted = [
                k for k, line in found.last.items() if line.state == LIFTED and self._is_stopped(k)
            ]
            self._last.update(found.last)
            self._sessions.update({line.session: k for k, line in found.last.items()})
            problem = None
            if found.skipped:
                problem = self._problem(f"Lines of the file of stops not read: {found.skipped}")
            return stopped, lifted, problem

    def _problem(self, text: str) -> str | None:
        if text == self._reported:
            return None
        self._reported = text
        return text

    def _is_stopped(self, key: str) -> bool:
        line = self._last.get(key)
        return line is not None and line.state == STOPPED

    def stopped(self) -> list[str]:
        """Every conversation the file says is stopped, oldest first."""
        with self._lock:
            return [key for key in self._last if self._is_stopped(key)]

    def find(self, key: str, session: str | None = None) -> str | None:
        """The stopped conversation in the file that ``key`` or ``session`` names, if any.

        ``session`` is kept in mind, for the line of a stop that may follow. A
        stop already in the file gets a line with it, because the host can give a
        stopped conversation a new session.
        """
        with self._lock:
            if session and session != key:
                self._current[key] = session
                self._current.move_to_end(key)
                if len(self._current) > _MAX_SESSIONS:
                    self._current.popitem(last=False)
            for name in (key, session):
                for found in (name, self._sessions.get(name)) if name else ():
                    if found and self._is_stopped(found):
                        if session and session != found and session not in self._sessions:
                            self._name_session(found, session)
                        return found
            return None

    def _name_session(self, key: str, session: str) -> None:
        line = replace(self._last[key], session=session)
        try:
            add_stop_line(self.path, key, line)
        except OSError as exc:  # The next call tries again.
            logger.warning("PETASOS_STOPS_SESSION_NOT_SAVED: %s", exc.strerror)
            return
        self._last[key] = line
        self._sessions[session] = key

    def lifted(self, key: str) -> bool:
        """True when a person lifted the stop of ``key`` and nothing stopped it again."""
        with self._lock:
            line = self._last.get(key)
            return line is not None and line.state == LIFTED

    def add(self, key: str) -> str | None:
        """Keep a stop. Returns the problem when it could not be written."""
        with self._lock:
            if self._is_stopped(key):
                return None
            session = self._current.get(key, "")
            line = StopLine(STOPPED, self._now(), session=session)
            try:
                add_stop_line(self.path, key, line)
            except OSError as exc:
                return f"The stop could not be saved: {exc.strerror}"
            self._last.pop(key, None)
            self._last[key] = line
            self._sessions[session] = key
            return None
