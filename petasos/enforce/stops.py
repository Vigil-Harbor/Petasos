"""The conversations Petasos stopped, in a file that outlasts the process.

JSON lines, each with a conversation's id, a time and what happened: it was
``stopped``, it was ``lifted``, or it was ``named``, which adds a session id the
host uses for a stopped conversation. The host can lose the way from a session
to its conversation, and the stop must hold all the same. A line holds no text,
no rule and no score.

Every write happens under one lock that all processes share, and looks at the
file as it is then. A lift is final: only a ``stopped`` line with a later time,
written for a new stop, stops that conversation again.
"""

from __future__ import annotations

import errno
import json
import logging
import math
import os
import sys
import threading
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from petasos.session.stop_paths import stops_lock_path, stops_tmp_path

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

logger = logging.getLogger("petasos.enforce")

STOPPED: Final = "stopped"
LIFTED: Final = "lifted"
NAMED: Final = "named"
State = Literal["stopped", "lifted", "named"]
_MAX_SESSIONS = 10_000
# A writer holds the lock for as long as it takes to read the file and add a line.
_LOCK_WAIT = 2.0


@dataclass(frozen=True, slots=True)
class StopLine:
    """What the file says about one conversation. ``at`` is wall-clock time."""

    state: State
    at: float
    by: str = ""
    sessions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StopFile:
    """The file as read: what holds for each conversation, oldest first."""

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
        by, sessions = found.get("by", ""), found.get("sessions", [])
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    if not isinstance(key, str) or not key or state not in (STOPPED, LIFTED, NAMED):
        return None
    if isinstance(at, bool) or not isinstance(at, int | float):
        return None
    try:
        when = float(at)
    except OverflowError:
        # A whole number too large to be a time.
        return None
    if not math.isfinite(when):
        return None
    names = sessions if isinstance(sessions, list) else []
    return key, StopLine(
        state,
        when,
        by if isinstance(by, str) else "",
        tuple(name for name in names if isinstance(name, str) and name),
    )


def _apply(last: dict[str, StopLine], key: str, line: StopLine) -> None:
    """Add what ``line`` says to ``last``. It cannot undo a lift that came later."""
    old = last.get(key)
    if old is not None:
        line = replace(line, sessions=tuple(dict.fromkeys(old.sessions + line.sessions)))
    if line.state == NAMED:
        if old is not None:
            last[key] = replace(old, sessions=line.sessions)
        return
    if old is not None and line.state == STOPPED:
        if old.state == STOPPED:
            line = replace(line, at=old.at)
        elif line.at <= old.at:
            return
    last.pop(key, None)
    last[key] = line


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
        else:
            _apply(last, *parsed)
    return StopFile(last, skipped, len(raw_lines))


def add_stop(path: str, key: str, at: float, session: str = "") -> StopLine:
    """Keep a new stop of ``key``. Raises ``OSError`` when it cannot be written."""
    names = (session,) if session else ()
    with _writing(path) as found:
        old = found.last.get(key)
        if old is not None and old.state == STOPPED:
            if set(names) <= set(old.sessions):
                return old
            line = StopLine(NAMED, at, sessions=names)
        else:
            # Later than the lift before it, also when the clock was set back.
            at = at if old is None else max(at, math.nextafter(old.at, math.inf))
            line = StopLine(STOPPED, at, sessions=names)
        _append(path, key, line)
        _apply(found.last, key, line)
        return found.last[key]


def name_session(path: str, key: str, session: str) -> None:
    """Add ``session`` to the stop of ``key``, unless that was lifted. Raises ``OSError``."""
    with _writing(path) as found:
        old = found.stopped.get(key)
        if old is not None and session not in old.sessions:
            _append(path, key, StopLine(NAMED, old.at, sessions=(session,)))


def lift(path: str, key: str, at: float, by: str = "") -> bool:
    """Lift the stop of ``key``. False when it is not stopped. Raises ``OSError``."""
    with _writing(path) as found:
        old = found.stopped.get(key)
        if old is None:
            return False
        _append(path, key, StopLine(LIFTED, max(at, old.at), by))
        return True


def trim_stops(path: str, cap: int) -> None:
    """Rewrite a file of more than ``cap`` lines, one line for each conversation.

    Only lifted conversations go, the oldest first. A stop that was not lifted stays,
    also when there are more than ``cap``. So do the newest lifts, one for every
    hundred of ``cap`` and at least one, however many stops there are: a process that
    knew the stop and has not looked since learns of the lift from that line alone.
    A file with a line that cannot be read is left alone: that line may name a stop.
    Raises ``OSError`` when it fails, and the file is then as it was.
    """
    with _writing(path) as found:
        lifted = [key for key, line in found.last.items() if line.state == LIFTED]
        spare = min(len(found.last) - cap, len(lifted) - max(1, cap // 100))
        kept = dict(found.last)
        for key in lifted[: max(0, spare)]:
            del kept[key]
        if found.skipped or found.lines <= cap or len(kept) == found.lines:
            return
        target = os.path.realpath(path)
        temporary = stops_tmp_path(os.path.abspath(path))
        try:
            with open(temporary, "wb") as handle:
                now = os.stat(target)
                if sys.platform != "win32":
                    os.fchown(handle.fileno(), now.st_uid, now.st_gid)
                    os.fchmod(handle.fileno(), now.st_mode & 0o777)
                handle.writelines(_line(key, line) for key, line in kept.items())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            _keep_folder(target)
        except OSError:
            Path(temporary).unlink(missing_ok=True)
            raise


@contextmanager
def _writing(path: str) -> Iterator[StopFile]:
    """The file as it is now, with every other writer kept out for as long as this lasts."""
    # Not at the top: the module brings what a download needs.
    from petasos.scanners.model_store import ModelBusyError, model_lock

    # Placed first: a name written from the working folder shares its target's lock too.
    guard = stops_lock_path(os.path.abspath(path))
    try:
        with model_lock(Path(guard), timeout=_LOCK_WAIT):
            _share(guard)
            yield read_stops(path)
    except ModelBusyError as exc:
        raise TimeoutError(errno.EAGAIN, "another process holds it") from exc


def _share(path: str) -> None:
    """Give a file that root made to the owner of the folder, whose Hermes writes it too."""
    if sys.platform != "win32" and os.geteuid() == 0:
        folder = os.stat(os.path.dirname(os.path.abspath(path)))
        os.chown(path, folder.st_uid, folder.st_gid)


def _line(key: str, line: StopLine) -> bytes:
    fields: dict[str, object] = {"id": key, "state": line.state, "at": line.at}
    if line.by:
        fields["by"] = line.by
    if line.sessions:
        fields["sessions"] = line.sessions
    return json.dumps(fields).encode("ascii") + b"\n"


def _append(path: str, key: str, line: StopLine) -> None:
    text = _line(key, line)
    is_new = not os.path.exists(path)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, 0o600), "r+b") as handle:
        if handle.seek(0, os.SEEK_END):
            handle.seek(-1, os.SEEK_END)
            # A line that was cut off must not swallow this one.
            if handle.read(1) != b"\n":
                text = b"\n" + text
        handle.write(text)
        # Kept before it is said to be: a stop or a lift that the caller was told
        # of must not go with the power.
        handle.flush()
        os.fsync(handle.fileno())
    if is_new:
        _share(path)
        _keep_folder(path)


def _keep_folder(path: str) -> None:
    """Make the folder's entry for ``path`` last too. Windows has no way to ask."""
    if sys.platform == "win32":
        return
    try:
        folder = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(folder)
    except OSError:
        # Some file systems cannot do this for a folder. The file itself is kept.
        pass
    finally:
        os.close(folder)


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
        self._cap: int | None = None
        self._seen: tuple[int, int, int] | None = None
        self._last: dict[str, StopLine] = {}
        # The conversation each session id in the file belongs to.
        self._sessions: dict[str, str] = {}
        # The session of each conversation that goes by another id, newest last.
        self._current: OrderedDict[str, str] = OrderedDict()
        self._reported: str | None = None

    def trim(self, cap: int) -> None:
        """Keep the file near ``cap`` lines, now and after each line added from here on."""
        with self._lock:
            self._cap = cap
            self._trim()

    def _trim(self) -> None:
        if self._cap is None or not os.path.exists(self.path):
            return
        try:
            trim_stops(self.path, self._cap)
        except OSError as exc:
            logger.warning("PETASOS_STOPS_TRIM_FAILED: %s", exc.strerror)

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
            for key, line in found.last.items():
                self._sessions.update(dict.fromkeys(line.sessions, key))
            problem = None
            if found.skipped:
                problem = self._problem(
                    f"Lines of the file of stops that cannot be read: {found.skipped}. "
                    "A stop on such a line does not hold"
                )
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
        try:
            name_session(self.path, key, session)
        except OSError as exc:  # The next call tries again.
            logger.warning("PETASOS_STOPS_SESSION_NOT_SAVED: %s", exc.strerror)
            return
        self._sessions[session] = key
        self._trim()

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
            try:
                line = add_stop(self.path, key, self._now(), session)
            except OSError as exc:
                return f"The stop could not be saved: {exc.strerror}"
            self._last.pop(key, None)
            self._last[key] = line
            self._sessions.update(dict.fromkeys(line.sessions, key))
            self._trim()
            return None
