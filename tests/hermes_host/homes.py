"""Remove the Hermes homes a finished run made, and bound the ones it leaves.

A home that installs anything is over a gigabyte. The pytest hooks in
``conftest.py`` say which test or module each home belongs to and whether it
failed; this module owns the deletion. It deletes only a direct child of
``<sandbox>/homes`` that no running process names.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from typing import IO, TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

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
            if not _in_use(entry[2]):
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

    homes = sandbox.resolve() / "homes"
    # A link, or a path through one, does not resolve to itself.
    if home.parent != homes or home.resolve() != home:
        raise RuntimeError(f"refusing to delete a home outside {homes}: {home}")
    if banned := protected_directory(home, _account_home()):
        raise RuntimeError(f"refusing to delete a home under {banned}")
    if _in_use(home):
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
            for path in (sandbox / "homes").glob("*")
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


def _in_use(home: Path) -> bool:
    """True while a process names ``home`` in its arguments or environment."""
    listing = subprocess.run(["ps", "axeww"], capture_output=True, check=True).stdout
    return os.fsencode(home) in listing
