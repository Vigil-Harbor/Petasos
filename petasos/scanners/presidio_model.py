"""Pinned English spaCy releases, prepared outside any Python environment."""

from __future__ import annotations

import errno
import http.client
import importlib.metadata
import re
import ssl
import time
import urllib.error
import zipfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from petasos.scanners.model_check import MARKER, out_of_reach, tree_digest
from petasos.scanners.model_store import (
    HashMismatch,
    InsecureDownload,
    ModelBusyError,
    NoRoom,
    UnsafeArchive,
    fetch_verified,
    model_directory,
    model_lock,
    open_https,
    remove_replaced,
    require_room,
    unpack_model,
)
from petasos.scanners.prepare import PrepareContext, PrepareResult

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from urllib.request import Request


@dataclass(frozen=True, slots=True)
class ModelRelease:
    """A half-open spaCy range and an independently verified publisher wheel."""

    minimum: tuple[int, int, int]
    maximum: tuple[int, int, int]
    version: str
    sha256: str
    files_sha256: str
    """``tree_digest`` of the model folder this release unpacks to."""

    @property
    def url(self) -> str:
        """The immutable publisher release asset."""
        return (
            "https://github.com/explosion/spacy-models/releases/download/"
            f"en_core_web_lg-{self.version}/en_core_web_lg-{self.version}-py3-none-any.whl"
        )

    @property
    def prefix(self) -> str:
        """The wheel's model data directory; package Python is never extracted."""
        return f"en_core_web_lg/en_core_web_lg-{self.version}/"


# Both a local download's SHA-256 and the release body's published wheel
# checksum were checked. ``files_sha256`` was computed from each verified wheel
# by scripts/presidio_model_digests.py. Sources and reproduction are in
# docs/deployment/scanners.md.
RELEASES = (
    ModelRelease(
        (3, 4, 4),
        (3, 5, 0),
        "3.4.1",
        "7b1681d44181b1ae6517044c9beed90cb71faaa0d7dc92bf18fbe590847051d5",
        "076c3e16b271436c6b784b0f54131b314b76cb27c49ac1112f2a3a1150b39bbe",
    ),
    ModelRelease(
        (3, 5, 0),
        (3, 6, 0),
        "3.5.0",
        "c8ac64840c1eb3e3ca7bd38bd1e1c48fb0faeb2449d54d01d5ce629af4595775",
        "a749a1e60e36b1c0f35b1633769414761d928891fe6a11e387104fec63ed3602",
    ),
    ModelRelease(
        (3, 6, 0),
        (3, 7, 0),
        "3.6.0",
        "9012584a8fcf5bc61bedb13a4b511fb81ffff9f770958ee06366671be10632e9",
        "7db2d53dcc2338e12ac7406ab5eaf247b9f6a12b5b961fccd24bb3a62aee439d",
    ),
    ModelRelease(
        (3, 7, 0),
        (3, 7, 2),
        "3.7.0",
        "708da1110fbe1163d059de34a2cbedb1db65c26e1e624ca925897a2711cb7d77",
        "6eb041f71c7e907633d31e926a36437de01b79bece2f8139c2f2eee6bb1c5942",
    ),
    ModelRelease(
        (3, 7, 2),
        (3, 8, 0),
        "3.7.1",
        "ab70aeb6172cde82508f7739f35ebc9918a3d07debeed637403c8f794ba3d3dc",
        "9fe79bba6ab046f04a5ffcfaf55199d2b1bcaaad35eea591ffa33ab20c4a2069",
    ),
    ModelRelease(
        (3, 8, 0),
        (3, 9, 0),
        "3.8.0",
        "293e9547a655b25499198ab15a525b05b9407a75f10255e405e8c3854329ab63",
        "ca5789fd9b024448bbb91d70e7e18b88146ceb5d646f8c0a1c5978f8cfe21bfb",
    ),
)


def installed_spacy() -> str:
    """Read version metadata without importing the backend."""
    return importlib.metadata.version("spacy")


def release_for(
    version: str, releases: tuple[ModelRelease, ...] = RELEASES
) -> ModelRelease | None:
    """No guess or network lookup for an unknown or prerelease spaCy version."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return None
    current = tuple(int(p) for p in version.split("."))
    return next((r for r in releases if r.minimum <= current < r.maximum), None)


def _destination(release: ModelRelease) -> Path:
    return (
        model_directory() / "presidio" / f"en_core_web_lg-{release.version}-{release.sha256[:16]}"
    )


def model_folder() -> tuple[Path, ModelRelease] | None:
    """Where this environment's model belongs, whether or not it is there."""
    try:
        release = release_for(installed_spacy())
        return None if release is None else (_destination(release), release)
    except (OSError, importlib.metadata.PackageNotFoundError):
        return None


def _complete(path: Path, release: ModelRelease) -> bool:
    try:
        return (
            (path / MARKER).read_text(encoding="ascii") == release.sha256
            and (path / "config.cfg").is_file()
            and (path / "meta.json").is_file()
        )
    except (OSError, UnicodeError):
        return False


def prepared_release() -> tuple[Path, ModelRelease] | None:
    """The complete prepared model and its release, without imports or network."""
    found = model_folder()
    return found if found is not None and _complete(*found) else None


def prepared_model() -> Path | None:
    """The complete verified model for this environment, without imports or network."""
    found = prepared_release()
    return None if found is None else found[0]


def model_matches(path: Path, release: ModelRelease) -> bool:
    """Whether the model folder holds exactly the files the release unpacks to.

    Raises ``OSError`` when a file or folder cannot be read.
    """
    return tree_digest(path) == release.files_sha256


MODEL_MISSING = (
    "Presidio is installed but its English model is missing; run petasos scanner prepare presidio."
)
MODEL_ALTERED = (
    "Presidio's English model failed its hash check; run petasos scanner prepare presidio."
)
MODEL_UNREADABLE = (
    "Presidio's English model is there but could not be read; check who may read its folder."
)
MODEL_FAULTS = frozenset({MODEL_MISSING, MODEL_ALTERED, MODEL_UNREADABLE})


def absent_reason() -> str:
    """Why ``prepared_model`` found none: it is not there, or this account may not look."""
    found = model_folder()
    if found is None:
        return MODEL_MISSING
    marker = found[0] / MARKER
    try:
        with marker.open("rb"):
            pass
    except (FileNotFoundError, NotADirectoryError):
        return MODEL_MISSING
    except OSError:
        return MODEL_UNREADABLE
    names = ("config.cfg", "meta.json")
    return MODEL_UNREADABLE if out_of_reach(found[0] / n for n in names) else MODEL_MISSING


def read_failure(exc: Exception) -> str:
    """What a failed read of the prepared model's files means."""
    # Not found: it went between the two looks.
    return absent_reason() if isinstance(exc, FileNotFoundError) else MODEL_UNREADABLE


def _validate_model(path: Path) -> None:
    import spacy

    # Loading a directory never invokes spaCy's downloader or pip.
    spacy.load(path)


def _loads(path: Path, validate: Callable[[Path], None]) -> bool:
    # A published model can be damaged later; the files being present is not
    # enough for the command that is offered as the repair to say "ready".
    try:
        validate(path)
    except Exception:
        return False
    return True


def _intact(path: Path, release: ModelRelease) -> bool:
    # A file that cannot be read cannot be loaded either, so it is replaced like
    # a damaged one. A folder that cannot be removed still reports its own error.
    try:
        return _complete(path, release) and model_matches(path, release)
    except OSError:
        return False


_PROGRESS_SECONDS = 10.0


def _megabytes(size: int) -> int:
    return round(size / 1_000_000)


def _progress(context: PrepareContext, folder: Path) -> Callable[[int, int], None]:
    """Refuse a download that cannot fit, then report it every few seconds."""
    last: float | None = None

    def report(done: int, total: int) -> None:
        nonlocal last
        now = time.monotonic()
        if last is None:
            last = now
            # The archive is unpacked beside itself, and its files barely compress.
            if total:
                require_room(total - done + total * 11 // 10, folder)
        elif now - last >= _PROGRESS_SECONDS and total:
            last = now
            context.say(f"Presidio's English model: {_megabytes(done)} of {_megabytes(total)} MB.")

    return report


def prepare_presidio(
    context: PrepareContext,
    *,
    releases: tuple[ModelRelease, ...] = RELEASES,
    open_url: Callable[[Request], Any] = open_https,
    validate: Callable[[Path], None] = _validate_model,
) -> PrepareResult:
    """Resume, verify, unpack and validate the matching English model explicitly."""
    retry = context.retry_command
    # The published model, while nothing has begun to replace it.
    in_place: Path | None = None
    try:
        version = installed_spacy()
    except importlib.metadata.PackageNotFoundError:
        return PrepareResult(
            "not_installed", f"Install petasos[presidio], then run {retry} again."
        )
    release = release_for(version, releases)
    if release is None:
        return PrepareResult(
            "unsupported_version",
            f"No verified English model is listed for spaCy {version}; "
            f"update Petasos, then run {retry} again.",
        )
    try:
        path = _destination(release)
        with model_lock(path.with_name(path.name + ".lock")):
            archive = path.with_name(path.name + ".whl")
            in_place = path
            # The digest comes first, so spaCy never loads an altered folder.
            if _intact(path, release) and _loads(path, validate):
                # Left behind when a setup stopped between publishing and cleanup.
                archive.unlink(missing_ok=True)
                remove_replaced(path)
                return PrepareResult("ready", "Presidio's English model is ready.")
            if path.exists():
                # Never loaded or merged, and kept until its replacement is
                # verified: a copy that only cannot be read is not lost offline.
                in_place = None
                if path.resolve() != path.parent.resolve() / path.name:
                    raise OSError("the model folder is a link")
            if not archive.is_file():
                partial = archive.with_suffix(".partial")
                kept = partial.stat().st_size if partial.exists() else 0
                context.say(
                    "Downloading Presidio's English model, several hundred megabytes. "
                    "This can take a few minutes."
                    if _megabytes(kept) == 0
                    else "Going on with the download of Presidio's English model: "
                    f"{_megabytes(kept)} MB are already here."
                )
            fetch_verified(
                release.url,
                release.sha256,
                archive,
                open_url=open_url,
                progress=_progress(context, archive.parent),
            )

            def checked(stage: Path) -> None:
                # Before the marker is written and the folder published: a
                # shipped digest that does not match publishes nothing.
                if tree_digest(stage) != release.files_sha256:
                    raise RuntimeError("model files do not match the shipped digest")
                validate(stage)

            if not path.exists():
                in_place = path
            unpack_model(archive, path, release.prefix, release.sha256, validate=checked)
            # The published directory is the copy that is used; the archive would
            # only double the space the model takes.
            archive.unlink(missing_ok=True)
        return PrepareResult("ready", "Presidio's English model is ready.")
    except KeyboardInterrupt:
        if in_place is not None and _complete(in_place, release):
            return PrepareResult(
                "check_stopped",
                "Presidio's English model is in place, but the check of its files was stopped; "
                f"run {retry} again to finish the check.",
            )
        return PrepareResult(
            "interrupted", f"Presidio setup was interrupted; run {retry} again to resume."
        )
    except ModelBusyError:
        return PrepareResult(
            "busy", f"Another Presidio setup is still running; wait for it and run {retry} again."
        )
    except InsecureDownload:
        return PrepareResult(
            "insecure_download",
            "The English model download was sent somewhere that is not HTTPS; "
            f"check the proxy settings and run {retry} again.",
        )
    except HashMismatch:
        return PrepareResult(
            "hash_mismatch",
            "The English model download failed verification; "
            f"run {retry} again to fetch a new copy.",
        )
    except (UnsafeArchive, zipfile.BadZipFile):
        return PrepareResult(
            "unsafe_archive",
            "The English model archive could not be safely unpacked; "
            f"update Petasos and run {retry}.",
        )
    except urllib.error.HTTPError as exc:
        return PrepareResult(
            "server_refused",
            f"The server that holds the English model answered with error {exc.code}. "
            f"If you use a proxy, check that it allows github.com; then run {retry} again.",
        )
    except (
        TimeoutError,
        urllib.error.URLError,
        http.client.HTTPException,
        ConnectionError,
    ) as exc:
        if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
            return PrepareResult(
                "untrusted_certificate",
                "The certificate of the server that holds the English model could not be "
                "verified, which a proxy that reads HTTPS can cause; fix the certificates of "
                f"this machine, then run {retry} again.",
            )
        return PrepareResult(
            "offline",
            f"The English model download is offline or timed out; run {retry} to resume.",
        )
    except NoRoom as exc:
        return PrepareResult(
            "disk_full",
            "There is not enough disk space for the English model: setting it up needs about "
            f"{_megabytes(exc.needed)} MB and {_megabytes(exc.free)} MB are free; "
            f"free space and run {retry}.",
        )
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            return PrepareResult(
                "disk_full",
                "There is not enough disk space for the English model; "
                f"free space and run {retry}.",
            )
        return PrepareResult(
            "storage_error",
            f"The English model could not be saved; check folder access and run {retry}.",
        )
    except Exception:
        return PrepareResult(
            "invalid_model",
            f"The English model could not be loaded; update Petasos and run {retry}.",
        )


__all__ = [
    "MODEL_ALTERED",
    "MODEL_FAULTS",
    "MODEL_MISSING",
    "MODEL_UNREADABLE",
    "absent_reason",
    "model_folder",
    "model_matches",
    "prepare_presidio",
    "prepared_model",
    "prepared_release",
    "read_failure",
]
