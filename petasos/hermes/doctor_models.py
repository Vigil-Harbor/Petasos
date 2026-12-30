"""Look at the optional scanners' model files for a report that must not hang.

Reading a model can take a second or, on a slow disk, minutes. Each read runs
in a thread of its own and the report waits for it only so long. The scanners
remember their answer while the files keep their size and modification time.
"""

from __future__ import annotations

import os
import stat
import threading
import time
from contextvars import copy_context
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from petasos.hermes.invocation import command, quote_path
from petasos.model import ScanResult
from petasos.scanners import presidio_model, prompt_guard
from petasos.scanners.model_check import fault_of, is_unreadable

if TYPE_CHECKING:
    from petasos.scanners.registry import Composition, ScannerStatus

# Below the 20 seconds a browser waits for the dashboard's status.
MODEL_WAIT = 10.0
# Long enough to hear a remembered answer, and all a caller on an event loop may wait.
GLANCE = 0.2


# Two requests at once must not both find no read and start one each.
_starting = threading.Lock()


@dataclass(frozen=True, slots=True)
class ModelNote:
    """What the report says about one scanner's model.

    ``unfinished`` means the read is still going on, so nothing is known to be
    wrong. ``running`` means the scanner works from memory and its next start
    cannot use the files. Otherwise the scanner cannot run. ``fix`` is what
    repairs either.
    """

    summary: str
    meaning: str = ""
    fix: str = ""
    unfinished: bool = False
    running: bool = False


class _Read(threading.Thread):
    def __init__(self, status: ScannerStatus, scanner: object) -> None:
        super().__init__(name=f"petasos-model-{status.id}", daemon=True)
        self.status = status
        self.scanner = scanner
        self.started = time.monotonic()
        self.note: ModelNote | None = None
        # A thread starts without the home and entry point its commands must name.
        self.scope = copy_context()
        self.again = command("doctor")
        # Found in this thread, because the look for them can stall as well.
        self.places: tuple[Path, Path] | None = None

    def run(self) -> None:
        self.scope.run(self._read)

    def _read(self) -> None:
        try:
            note = _look(self)
            loaded = getattr(self.scanner, "model_loaded", None)
            if note is not None and callable(loaded) and loaded():
                note = _still_running(note)
            self.note = note
        except Exception as exc:
            reason = str(exc).strip() or type(exc).__name__
            self.note = ModelNote(
                f"{self.status.label}'s model could not be checked.",
                reason,
                f"Run {self.again} again.",
            )


def _reading(status: ScannerStatus) -> _Read | None:
    """The read of this scanner's model that is still going on for this same report.

    A process that serves two homes has a read for each: a note names its home.
    A scanner that lost its model since a read began is looked at again.
    """
    again = command("doctor")
    for thread in threading.enumerate():
        if (
            isinstance(thread, _Read)
            and (thread.status.id, thread.status.state) == (status.id, status.state)
            and thread.again == again
        ):
            return thread
    return None


def model_notes(composition: Composition, *, wait: float) -> dict[str, ModelNote]:
    """A note for each scanner whose model needs one, by scanner id.

    Returns after about ``wait`` seconds even when a read has not finished. A
    later call finds that read again and does not start a second one, and does
    not give it another ``wait`` seconds either.
    """
    scanners = {scanner.name: scanner for scanner in composition.scanners}
    reads: dict[str, _Read] = {}
    for status in composition.statuses:
        if status.state == "active" or _cause(status, status.reason) is not None:
            with _starting:
                read = _reading(status)
                if read is None:
                    read = _Read(status, scanners.get(status.id))
                    read.start()
            reads[status.id] = read
    asked = time.monotonic()
    notes: dict[str, ModelNote] = {}
    for scanner_id, read in reads.items():
        until = max(read.started + wait, asked + min(wait, GLANCE))
        read.join(max(0.0, until - time.monotonic()))
        if read.is_alive() and read.status.state != "active":
            cause = _cause(read.status, read.status.reason)
            notes[scanner_id] = _repair(read.status, cause, read.places)
        elif read.is_alive():
            notes[scanner_id] = ModelNote(
                f"{read.status.label} is in use, but its model was not checked for damage.",
                f"Doctor could not finish checking the model's files in {MODEL_WAIT:g} seconds. "
                "They are present. Petasos checks them again before it uses them.",
                unfinished=True,
            )
        elif read.note is not None:
            notes[scanner_id] = read.note
    return notes


def _cause(status: ScannerStatus, reason: str | None) -> str | None:
    if is_unreadable(status.id, reason):
        return "unreadable"
    fault = fault_of(ScanResult(status.id, (), error=reason))
    return None if fault is None else fault.cause


def _look(read: _Read) -> ModelNote | None:
    status = read.status
    reason = status.reason
    if status.state == "active":
        check = getattr(read.scanner, "check_model", None)
        reason = check() if callable(check) else None
    cause = _cause(status, reason)
    if cause is None:
        return ModelNote(reason) if isinstance(reason, str) and reason else None
    places = read.places = _folders(status.id)
    blocked = None if places is None else _blocked(places[0])
    if places is not None and blocked is not None:
        return ModelNote(
            _unreadable(status),
            f"This account has no permission to read {blocked}. The file may be undamaged.",
            _give_access(places[1], blocked),
        )
    return _repair(status, cause, places)


def _repair(
    status: ScannerStatus, cause: str | None, places: tuple[Path, Path] | None
) -> ModelNote:
    """The note for a known fault. Reads nothing, so it is safe when a read stalls."""
    model = "its English model" if status.id == "presidio" else "its model"
    if cause == "unreadable":
        where = "the model's folder" if places is None else str(places[1])
        return ModelNote(
            _unreadable(status),
            "The file may be undamaged.",
            f"Give this account permission to read {where}, then run {command('doctor')} again.",
        )
    wrong = (
        f"{model} is missing"
        if cause == "missing"
        else f"a file of {model} is damaged or was changed"
    )
    return ModelNote(
        f"{status.label} is installed but {wrong}.", fix=command(f"scanner add {status.id}")
    )


def _unreadable(status: ScannerStatus) -> str:
    """The scanner's own words for it, which its next scan reports too."""
    words = (
        presidio_model.MODEL_UNREADABLE if status.id == "presidio" else prompt_guard._UNREADABLE
    )
    return words.partition(";")[0] + "."


def _still_running(note: ModelNote) -> ModelNote:
    later = (
        "The scanner works from memory for now. The next start cannot use the files on the disk."
    )
    return replace(
        note,
        summary=note.summary.replace(" is installed but ", " is running, but ", 1),
        meaning=f"{later} {note.meaning}".strip(),
        running=True,
    )


def _folders(scanner_id: str) -> tuple[Path, Path] | None:
    """The folder the scanner reads, and the one that holds all of that model's files."""
    if scanner_id == "prompt_guard":
        # On Linux and macOS the snapshot holds links into the repository folder.
        return Path(prompt_guard._snapshot_dir()), Path(prompt_guard.repository_directory())
    found = presidio_model.model_folder()
    return None if found is None else (found[0], found[0])


def _blocked(folder: Path) -> Path | None:
    """The first file or folder below ``folder`` this account may not read."""
    refused: list[str] = []

    def note(error: OSError) -> None:
        if isinstance(error, PermissionError):
            refused.append(str(error.filename or folder))

    for parent, _folders_below, names in os.walk(folder, onerror=note):
        for name in names:
            path = os.path.join(parent, name)
            try:
                with open(path, "rb"):
                    pass
            except PermissionError:
                refused.append(path)
            except OSError:
                continue
            if refused:
                break
        if refused:
            break
    return Path(refused[0]) if refused else None


def _give_access(folder: Path, blocked: Path) -> str:
    """The command that restores read access when it is this account's to give."""
    user = getattr(os, "getuid", None)
    try:
        info = blocked.stat()
        mine = user is not None and folder.stat().st_uid == info.st_uid == user()
        if mine and not info.st_mode & stat.S_IRUSR:
            return f"chmod -R u+rX {quote_path(folder)}"
    except OSError:
        pass
    return f"Give this account permission to read {folder}, then run {command('doctor')} again."
