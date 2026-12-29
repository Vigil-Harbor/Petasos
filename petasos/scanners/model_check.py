"""Check a prepared model's files against digests shipped in the package.

Standard library only, and no scanner import at module level. See
docs/architecture/rationale.md, "Model integrity at load".
"""

from __future__ import annotations

import hashlib
import itertools
import os
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterable

    from petasos.model import ScanResult

# Files an operating system's file browser may add to any folder. No model
# loader reads them, so they are neither hashed nor counted as extra.
SYSTEM_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
# Setup's own marker in Presidio's model folder. It is not trusted either.
MARKER = ".petasos-verified"
# The line an entry that is not a regular file adds. No shipped digest
# contains one, so such an entry is a mismatch that was fully read.
_NOT_A_FILE = "not-a-file"
_CHUNK = 1024 * 1024

ModelCause = Literal["missing", "altered"]
SignatureEntry = tuple[str, int | None, int | None, int | None, int | None]
Signature = tuple[SignatureEntry, ...]

_unlisted = itertools.count()


@dataclass(frozen=True, slots=True)
class ModelFile:
    """Publisher size and git-blob SHA-1 or LFS SHA-256, never a cache ETag."""

    name: str
    size: int
    digest: str


@dataclass(frozen=True, slots=True)
class ModelFault:
    """A scanner whose prepared model is missing or failed its hash check."""

    scanner_id: str
    label: str
    cause: ModelCause


def file_matches(path: Path, file: ModelFile) -> bool:
    """Size, then SHA-256 for a 64-character digest or git-blob SHA-1 for a 40-character one.

    Raises ``OSError`` when the file cannot be read, so a caller can tell
    "could not read" from "read and differs".
    """
    if path.stat().st_size != file.size:
        return False
    with path.open("rb") as stream:
        if len(file.digest) == 64:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            blob = hashlib.sha1(f"blob {file.size}\0".encode(), usedforsecurity=False)
            while chunk := stream.read(_CHUNK):
                blob.update(chunk)
            digest = blob.hexdigest()
    return digest == file.digest


def out_of_reach(paths: Iterable[Path]) -> bool:
    """Whether this account cannot even look at one of ``paths``.

    ``Path.is_file`` says no for that too, which reads as "never downloaded".
    """
    for path in paths:
        try:
            path.stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return True
    return False


def _plain_name(name: str) -> bool:
    if "\n" in name:
        return False
    try:
        name.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _skipped(relative: str) -> bool:
    return relative == MARKER or PurePosixPath(relative).name in SYSTEM_FILES


def _is_link(entry: os.DirEntry[str]) -> bool:
    junction = getattr(entry, "is_junction", None)
    return entry.is_symlink() or (callable(junction) and bool(junction()))


def _walk(directory: Path) -> list[tuple[str, Path, bool]]:
    """Every entry under ``directory``: relative POSIX path, path, and whether it is a plain file.

    A link, a junction, anything that is neither a regular file nor a
    directory, and a name that is not plain text are reported and not entered.
    Raises ``OSError`` when a folder cannot be listed.
    """
    found: list[tuple[str, Path, bool]] = []
    pending: list[tuple[Path, str]] = [(directory, "")]
    while pending:
        folder, prefix = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                relative = prefix + entry.name
                path = Path(entry.path)
                if not _plain_name(entry.name) or _is_link(entry):
                    found.append((relative, path, False))
                elif entry.is_dir(follow_symlinks=False):
                    pending.append((path, relative + "/"))
                else:
                    found.append((relative, path, entry.is_file(follow_symlinks=False)))
    return found


def readable(directory: Path) -> bool:
    """Whether every file ``tree_digest`` would hash can be opened now.

    A signature needs no read access, so losing it may not change one. A file
    another Windows process has locked a part of opens and still cannot be read.
    """
    try:
        for relative, path, plain in _walk(directory):
            if plain and not _skipped(relative):
                with path.open("rb"):
                    pass
    except OSError:
        return False
    return True


def _digest_lines(lines: list[tuple[str, str]]) -> str:
    total = hashlib.sha256()
    for relative, digest in sorted(lines, key=lambda line: line[0]):
        name = relative.encode("utf-8", "backslashreplace")
        total.update(digest.encode("ascii") + b"  " + name + b"\n")
    return total.hexdigest()


def tree_digest(directory: Path) -> str:
    """SHA-256 over ``"<sha256>  <relative path>\\n"`` lines sorted by path.

    The line format and order of Go's ``dirhash.Hash1``, written as hex. The
    top-level marker and operating-system files are left out; any other
    entry that is not a regular file adds a ``not-a-file`` line. Every file is
    opened once before any is hashed, so a permission error fails early.
    Raises ``OSError`` when a file or folder cannot be read.
    """
    entries = [item for item in _walk(directory) if not _skipped(item[0])]
    for _relative, path, plain in entries:
        if plain:
            with path.open("rb"):
                pass
    lines: list[tuple[str, str]] = []
    for relative, path, plain in entries:
        if not plain:
            lines.append((relative, _NOT_A_FILE))
            continue
        with path.open("rb") as stream:
            lines.append((relative, hashlib.file_digest(stream, "sha256").hexdigest()))
    return _digest_lines(lines)


def archive_tree_digest(archive: Path | IO[bytes], prefix: str) -> str:
    """``tree_digest`` of what ``unpack_model`` writes from ``archive`` under ``prefix``."""
    lines: list[tuple[str, str]] = []
    with zipfile.ZipFile(archive) as wheel:
        for info in wheel.infolist():
            name = info.filename
            if not name.startswith(prefix) or info.is_dir():
                continue
            relative = name.removeprefix(prefix)
            if not relative or _skipped(relative):
                continue
            mode = info.external_attr >> 16
            if not _plain_name(relative) or stat.S_IFMT(mode) not in {0, stat.S_IFREG}:
                lines.append((relative, _NOT_A_FILE))
                continue
            digest = hashlib.sha256()
            with wheel.open(info) as stream:
                while chunk := stream.read(_CHUNK):
                    digest.update(chunk)
            lines.append((relative, digest.hexdigest()))
    return _digest_lines(lines)


def signature(directory: Path, *, recursive: bool = True) -> Signature:
    """Size, modification time, inode and mode of each entry, links followed. Never raises.

    Opens no file, so a permission taken away shows only where the mode holds
    it, which a Windows access list does not. Every entry is included, the
    ignored names too, so adding or removing one changes the value. An entry
    that cannot be read contributes ``None`` fields; a folder that cannot be
    listed gives a value no earlier one can equal.
    """
    try:
        if recursive:
            names = [(relative, path) for relative, path, _plain in _walk(directory)]
        else:
            with os.scandir(directory) as entries:
                names = [(entry.name, Path(entry.path)) for entry in entries]
    except (OSError, ValueError):
        return (("", next(_unlisted), None, None, None),)
    found: list[SignatureEntry] = []
    for relative, path in sorted(names, key=lambda item: item[0]):
        try:
            info = path.stat()
        except (OSError, ValueError):
            found.append((relative, None, None, None, None))
            continue
        found.append((relative, info.st_size, info.st_mtime_ns, info.st_ino, info.st_mode))
    return tuple(found)


def is_unreadable(scanner_id: str, error: str | None) -> bool:
    """Whether ``error`` is that scanner's text for a model this account may not read.

    Not a ``ModelFault``: preparing the model again is not the repair.
    """
    if scanner_id == "presidio":
        from petasos.scanners import presidio_model

        return error == presidio_model.MODEL_UNREADABLE
    if scanner_id == "prompt_guard":
        from petasos.scanners import prompt_guard

        return error == prompt_guard._UNREADABLE
    return False


def fault_of(result: ScanResult) -> ModelFault | None:
    """The model fault a scan result reports, by its exact error text, or ``None``."""
    error = result.error
    if not error:
        return None
    if result.scanner_name == "presidio":
        from petasos.scanners import presidio_model

        if error == presidio_model.MODEL_MISSING:
            return ModelFault("presidio", "Presidio", "missing")
        if error == presidio_model.MODEL_ALTERED:
            return ModelFault("presidio", "Presidio", "altered")
        return None
    if result.scanner_name == "prompt_guard":
        from petasos.scanners import prompt_guard

        for allowed in (False, True):
            if error == prompt_guard._prerequisite_message(allow_model_download=allowed):
                return ModelFault("prompt_guard", "PromptGuard", "missing")
            if error == prompt_guard._altered_message(allow_model_download=allowed):
                return ModelFault("prompt_guard", "PromptGuard", "altered")
    return None


__all__ = [
    "ModelFault",
    "ModelFile",
    "Signature",
    "archive_tree_digest",
    "fault_of",
    "file_matches",
    "is_unreadable",
    "out_of_reach",
    "readable",
    "signature",
    "tree_digest",
]
