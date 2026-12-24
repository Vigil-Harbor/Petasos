"""Remove the Hermes homes a finished run made, and bound the ones it leaves.

A home that installs anything is over a gigabyte. The pytest hooks in
``conftest.py`` say which test or module each home belongs to and whether it
failed; this module owns the deletion. It deletes only a direct child of
``<sandbox>/homes`` that no process of that sandbox names.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import IO, TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

KEEP_ENV = "PETASOS_HERMES_KEEP_HOMES"
# Homes from earlier runs (failures, interruptions, demo_home.py) a new run leaves in place.
KEPT_FROM_EARLIER = 5
# Hermes 1.x installs its default plugins from a detached process that can outlive a test.
SETTLE_SECONDS = 60.0
_IN_USE = "a running process still uses it"

# The test or module now creating homes. Scripts that run without pytest leave it empty.
owner = ""
failed: set[str] = set()
notes: list[str] = []
_created: list[tuple[str, Path, Path]] = []
_busy: list[tuple[str, Path, Path]] = []
_locks: dict[Path, IO[str]] = {}
_PROC = Path("/proc")


def directory(sandbox: Path) -> Path:
    """``<sandbox>/homes``, the only directory homes are made in and deleted from."""
    homes = sandbox.resolve() / "homes"
    if homes.resolve() != homes:
        raise RuntimeError(f"refusing {homes}: it is a link, and its homes get deleted")
    return homes


def record(sandbox: Path, home: Path) -> None:
    """Remember who made ``home``, and hold the sandbox against pruning."""
    _hold(sandbox)
    _created.append((owner, sandbox, home))


def release(name: str) -> None:
    """Remove the homes ``name`` made, or note where they are when it failed.

    A home a process still uses is tried again at each later release, and
    ``settle`` waits for the last of them.
    """
    for entry in [*_busy, *(entry for entry in _created if entry[0] == name)]:
        made_by, sandbox, home = entry
        if os.environ.get(KEEP_ENV):
            reason = f"{KEEP_ENV} is set"
        elif made_by in failed:
            reason = "failed"
        else:
            reason = remove(sandbox, home)
        # Only now, so an interrupted deletion is tried again at the end of the run.
        (_busy if entry in _busy else _created).remove(entry)
        if reason == _IN_USE:
            _busy.append(entry)
        elif reason:
            _note(entry, reason)


def settle(seconds: float = SETTLE_SECONDS) -> None:
    """Release every home left at the end of a run, waiting for the ones in use."""
    for name in dict.fromkeys(entry[0] for entry in _created):
        release(name)
    deadline = time.monotonic() + seconds
    while _busy and time.monotonic() < deadline:
        time.sleep(0.5)
        for entry in list(_busy):
            if not _in_use(entry[1], entry[2]):
                release(entry[0])
    for entry in _busy:
        _note(entry, _IN_USE)
    _busy.clear()


def _note(entry: tuple[str, Path, Path], reason: str) -> None:
    made_by, _sandbox, home = entry
    notes.append(f"kept {home} ({made_by + ': ' if made_by else ''}{reason})")


def remove(sandbox: Path, home: Path) -> str:
    """Delete one home and its dashboard logs. Returns why it is still there, or ''."""
    from tests.hermes_host.sandbox_guard import _account_home, protected_directory

    homes = directory(sandbox)
    # A link, or a path through one, does not resolve to itself.
    if home.parent != homes or home.resolve() != home:
        raise RuntimeError(f"refusing to delete a home outside {homes}: {home}")
    if banned := protected_directory(home, _account_home()):
        raise RuntimeError(f"refusing to delete a home under {banned}")
    if _in_use(sandbox, home):
        return _IN_USE
    try:
        shutil.rmtree(home)
    except OSError as exc:
        return f"could not be removed: {exc}"
    logs = homes.with_name("tmp")
    if logs.resolve() == logs:  # a linked tmp keeps its logs elsewhere: leave them
        for log in logs.glob(f"dashboard-{home.name}*.log"):
            log.unlink(missing_ok=True)
    return ""


def prune(sandbox: Path) -> None:
    """Leave only the newest homes from earlier runs, unless another run is using them."""
    import fcntl

    if os.environ.get(KEEP_ENV) or sandbox in _locks:
        return
    with (sandbox / "homes.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        found = [
            path
            for path in directory(sandbox).glob("*")
            if path.is_dir() and not path.is_symlink()
        ]
        found.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        removed = sum(remove(sandbox, home) == "" for home in found[KEPT_FROM_EARLIER:])
        if removed:
            notes.append(f"removed {removed} homes left by earlier runs in {sandbox}")


def _hold(sandbox: Path) -> None:
    """Share the sandbox's lock until this process exits, so no other run prunes it."""
    import fcntl

    if sandbox not in _locks:
        lock = (sandbox / "homes.lock").open("a", encoding="utf-8")
        fcntl.flock(lock, fcntl.LOCK_SH)
        _locks[sandbox] = lock


def _in_use(sandbox: Path, home: Path) -> bool:
    """True while a process of this sandbox names ``home``."""
    return any(os.fsencode(home) in process for process in processes(sandbox))


def unreleased() -> list[Path]:
    """The homes this run made and has not removed."""
    return [home for _made_by, _sandbox, home in [*_busy, *_created]]


def stop_gateways(sandbox: Path, homes: Iterable[Path], *, wait: float = 10) -> list[int]:
    """Stop, by process id, each gateway serving one of ``homes``. Returns the ids found.

    No test may start one. From Hermes 1.0 a dashboard does unless told not to, in
    a session of its own, so stopping the dashboard leaves it running.
    """
    names = [os.fsencode(home) for home in homes]

    def running() -> list[int]:
        return [
            pid
            for pid, text in scan(sandbox)
            if b" gateway run" in text.replace(b"\0", b" ") and any(name in text for name in names)
        ]

    found = running()
    for sent in (signal.SIGTERM, signal.SIGKILL):
        for pid in running():
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, sent)
        deadline = time.monotonic() + wait
        while running() and time.monotonic() < deadline:
            time.sleep(0.2)
    return found


def processes(sandbox: Path) -> Iterator[bytes]:
    """The arguments and environment of each process whose program is in ``sandbox``."""
    return (text for _pid, text in scan(sandbox))


def scan(sandbox: Path) -> Iterator[tuple[int, bytes]]:
    """The id, and the arguments and environment, of each process of ``sandbox``.

    Of any other process, a live Hermes included, only enough of the program's
    path is read to tell that it is somewhere else.
    """
    inside = os.fsencode(sandbox.resolve()) + b"/"
    if not _PROC.is_dir():  # macOS, where ``comm`` is the program's path
        listing = subprocess.run(["ps", "-A", "-o", "pid=,comm="], capture_output=True, check=True)
        for line in listing.stdout.splitlines():
            pid, _, program = line.strip().partition(b" ")
            if program.strip().startswith(inside):
                shown = ["ps", "eww", "-o", "command=", "-p", pid.decode()]
                yield int(pid), subprocess.run(shown, capture_output=True, check=False).stdout
        return
    for entry in _PROC.glob("[0-9]*"):
        try:
            with (entry / "cmdline").open("rb", buffering=0) as command:
                if command.read(len(inside)) != inside:
                    continue
            text = (entry / "cmdline").read_bytes() + (entry / "environ").read_bytes()
            yield int(entry.name), text
        except OSError:  # it ended, or it is another user's
            continue
