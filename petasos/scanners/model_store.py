"""Bounded, resumable model archives and atomic publication, using only stdlib."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

MAX_DOWNLOAD_BYTES = 768 * 1024 * 1024
MAX_UNPACK_BYTES = 2 * 1024 * 1024 * 1024
MAX_ENTRIES = 4096
_CHUNK = 1024 * 1024


class ModelBusyError(TimeoutError):
    """Another preparation still owns the model lock."""


class UnsafeArchive(ValueError):
    """An archive cannot safely be extracted."""


class HashMismatch(ValueError):
    """The downloaded bytes are not the pinned release."""


def model_directory(
    *,
    platform: str | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Resolve PETASOS_MODEL_DIR, or the per-user cache outside Python environments.

    Windows uses local application data, falling back to AppData/Local. Facts
    can be supplied explicitly so either platform form can be tested anywhere.
    """
    env = os.environ if environ is None else environ
    override = env.get("PETASOS_MODEL_DIR", "")
    if override:
        try:
            return Path(override).expanduser().resolve()
        except RuntimeError as exc:
            # A link loop, before Python 3.13, or no home directory for "~".
            raise OSError(errno.ELOOP, "model directory cannot be resolved") from exc
    user = Path.home() if home is None else home
    if (os.name if platform is None else platform) == "nt":
        local = env.get("LOCALAPPDATA", "")
        base = Path(local) if local else user / "AppData" / "Local"
        return base / "petasos" / "models"
    return user / ".cache" / "petasos" / "models"


@contextmanager
def model_lock(path: Path, *, timeout: float = 30) -> Iterator[None]:
    """Hold an OS lock; process death releases it without stale-lock recovery."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                if time.monotonic() >= deadline:
                    raise ModelBusyError("another preparation is running") from exc
                time.sleep(0.1)
        try:
            yield
        finally:
            if sys.platform == "win32":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


class NoRoom(OSError):
    """The disk cannot hold what setup is about to write."""

    def __init__(self, needed: int, free: int) -> None:
        super().__init__(errno.ENOSPC, "not enough disk space")
        self.needed = needed
        self.free = free


def require_room(needed: int, folder: Path) -> None:
    """Raise ``NoRoom`` unless ``folder``'s disk has ``needed`` bytes free."""
    free = shutil.disk_usage(folder).free
    if free < needed:
        raise NoRoom(needed, free)


class InsecureDownload(ValueError):
    """The download, or a redirect of it, is not HTTPS."""


class _HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise InsecureDownload("model redirects must use HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_https(request: urllib.request.Request) -> Any:
    """Open HTTPS with proxy environment support and bounded socket waits."""
    if urllib.parse.urlsplit(request.full_url).scheme != "https":
        raise InsecureDownload("model downloads must use HTTPS")
    return urllib.request.build_opener(_HTTPSRedirect()).open(request, timeout=30)


def sha256(path: Path) -> str:
    """Hash a file without reading it all into memory."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch_verified(
    url: str,
    digest: str,
    archive: Path,
    *,
    open_url: Callable[[urllib.request.Request], Any] = open_https,
    progress: Callable[[int, int], None] | None = None,
) -> None:
    """Resume into a partial file, then publish only a matching archive.

    ``progress`` gets the bytes on disk and the full size, 0 when the server does
    not say: once before the first byte is written, then after each chunk.

    The caller holds the model lock. Injected transports are used by tests with
    loopback HTTP servers; the production transport refuses HTTP and downgrades.
    """
    # A file over the limit cannot be the model; it is not read to find that out.
    if archive.is_file():
        if archive.stat().st_size <= MAX_DOWNLOAD_BYTES and sha256(archive) == digest:
            return
        archive.unlink()
    partial = archive.with_suffix(".partial")
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > MAX_DOWNLOAD_BYTES:
        partial.unlink()
        offset = 0
    # A crash can leave all the bytes but no rename. Finish without a request.
    if offset and sha256(partial) == digest:
        os.replace(partial, archive)
        return
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = urllib.request.Request(url, headers=headers)
    try:
        response = open_url(request)
    except urllib.error.HTTPError as exc:
        if exc.code != 416 or not offset:
            raise
        # An obsolete or corrupt partial cannot be resumed; restart on retry.
        partial.unlink()
        raise ConnectionError("partial no longer matches the server") from exc
    with response:
        if response.status == 206:
            match = re.fullmatch(
                r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", "")
            )
            if (
                not match
                or int(match[1]) != offset
                or int(match[2]) < offset
                or int(match[2]) >= int(match[3])
            ):
                # The partial cannot be continued from what this server offers.
                # Keeping it would fail the same way on every retry.
                response.close()
                partial.unlink()
                raise ConnectionError("invalid resume response")
            total = int(match[3])
        elif response.status == 200:
            offset = 0
            total = int(response.headers.get("Content-Length", "0"))
        else:
            raise ConnectionError("unexpected download response")
        if total > MAX_DOWNLOAD_BYTES:
            raise UnsafeArchive("download exceeds the size limit")
        expected = response.headers.get("Content-Length")
        received = 0
        if progress is not None:
            progress(offset, total)
        with partial.open("ab" if offset else "wb") as stream:
            while chunk := response.read(_CHUNK):
                received += len(chunk)
                if offset + received > MAX_DOWNLOAD_BYTES:
                    raise UnsafeArchive("download exceeds the size limit")
                stream.write(chunk)
                if progress is not None:
                    progress(offset + received, total)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is not None and received != int(expected):
            raise ConnectionError("download interrupted")
        if total and offset + received != total:
            raise ConnectionError("download interrupted")
    if sha256(partial) != digest:
        partial.unlink()
        raise HashMismatch("release checksum did not match")
    os.replace(partial, archive)


def remove_replaced(destination: Path) -> None:
    """Delete old copies a new model took the place of. The caller holds the model lock."""
    for old in destination.parent.glob(f".{destination.name}-replaced-*"):
        # The new model works even where an old one cannot be deleted.
        shutil.rmtree(old, ignore_errors=True)


def _publish(stage: Path, destination: Path) -> None:
    """Put ``stage`` where ``destination`` is."""
    # Beside it, because moving a folder elsewhere needs write access to the folder.
    old = destination.with_name(f".{destination.name}-replaced-{uuid.uuid4().hex}")
    try:
        if destination.exists():
            os.replace(destination, old)
        os.replace(stage, destination)
    except BaseException:
        if old.exists() and not destination.exists():
            os.replace(old, destination)
        raise
    remove_replaced(destination)


def unpack_model(
    archive: Path,
    destination: Path,
    prefix: str,
    digest: str,
    *,
    validate: Callable[[Path], None],
) -> None:
    """Extract model data only, with bounds and no links or escaping paths.

    A ready marker and every model file move together in one directory rename.
    What was at ``destination`` stays until the new files are validated, and
    comes back when they cannot take its place. The caller verifies the archive
    and holds the model lock.
    """
    stage_prefix = f".{destination.name}-staging-"
    # Only this artifact's unpublished directories, while holding its lock.
    for old in destination.parent.glob(stage_prefix + "*"):
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)
    stage = Path(tempfile.mkdtemp(prefix=stage_prefix, dir=destination.parent))
    try:
        with zipfile.ZipFile(archive) as wheel:
            infos = wheel.infolist()
            if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNPACK_BYTES:
                raise UnsafeArchive("archive exceeds extraction limits")
            # Asked again here: a retry that kept the archive skips the download,
            # and the check before it. No margin: this must not refuse what fits.
            require_room(sum(i.file_size for i in infos if i.filename.startswith(prefix)), stage)
            seen: set[str] = set()
            for info in infos:
                name = info.filename
                parts = PurePosixPath(name).parts
                mode = info.external_attr >> 16
                if (
                    not parts
                    or name.startswith("/")
                    or "\\" in name
                    or any(p in {".", ".."} or ":" in p for p in parts)
                    or name.casefold() in seen
                    or stat.S_ISLNK(mode)
                    or (stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR})
                ):
                    raise UnsafeArchive("unsafe archive entry")
                seen.add(name.casefold())
                if not name.startswith(prefix) or info.is_dir():
                    continue
                relative = name.removeprefix(prefix)
                if not relative:
                    continue
                target = stage / relative
                if not target.resolve().is_relative_to(stage.resolve()):
                    raise UnsafeArchive("archive path escapes destination")
                target.parent.mkdir(parents=True, exist_ok=True)
                with wheel.open(info) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, _CHUNK)
                    output.flush()
                    os.fsync(output.fileno())
        if not (stage / "config.cfg").is_file() or not (stage / "meta.json").is_file():
            raise UnsafeArchive("archive has no complete model")
        validate(stage)
        with (stage / ".petasos-verified").open("w", encoding="ascii") as marker:
            marker.write(digest)
            marker.flush()
            os.fsync(marker.fileno())
        _publish(stage, destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


__all__ = ["model_directory"]
