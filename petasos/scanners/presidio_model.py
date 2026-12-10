"""Pinned English spaCy releases, prepared outside any Python environment."""

from __future__ import annotations

import errno
import http.client
import importlib.metadata
import re
import shutil
import urllib.error
import zipfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from petasos.scanners.model_store import (
    HashMismatch,
    InsecureDownload,
    ModelBusyError,
    UnsafeArchive,
    fetch_verified,
    model_directory,
    model_lock,
    open_https,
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
# checksum were checked. Sources and reproduction are in docs/deployment/scanners.md.
RELEASES = (
    ModelRelease(
        (3, 4, 4),
        (3, 5, 0),
        "3.4.1",
        "7b1681d44181b1ae6517044c9beed90cb71faaa0d7dc92bf18fbe590847051d5",
    ),
    ModelRelease(
        (3, 5, 0),
        (3, 6, 0),
        "3.5.0",
        "c8ac64840c1eb3e3ca7bd38bd1e1c48fb0faeb2449d54d01d5ce629af4595775",
    ),
    ModelRelease(
        (3, 6, 0),
        (3, 7, 0),
        "3.6.0",
        "9012584a8fcf5bc61bedb13a4b511fb81ffff9f770958ee06366671be10632e9",
    ),
    ModelRelease(
        (3, 7, 0),
        (3, 7, 2),
        "3.7.0",
        "708da1110fbe1163d059de34a2cbedb1db65c26e1e624ca925897a2711cb7d77",
    ),
    ModelRelease(
        (3, 7, 2),
        (3, 8, 0),
        "3.7.1",
        "ab70aeb6172cde82508f7739f35ebc9918a3d07debeed637403c8f794ba3d3dc",
    ),
    ModelRelease(
        (3, 8, 0),
        (3, 9, 0),
        "3.8.0",
        "293e9547a655b25499198ab15a525b05b9407a75f10255e405e8c3854329ab63",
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


def _complete(path: Path, release: ModelRelease) -> bool:
    try:
        return (
            (path / ".petasos-verified").read_text(encoding="ascii") == release.sha256
            and (path / "config.cfg").is_file()
            and (path / "meta.json").is_file()
        )
    except (OSError, UnicodeError):
        return False


def prepared_model() -> Path | None:
    """The complete verified model for this environment, without imports or network."""
    try:
        release = release_for(installed_spacy())
        if release is not None:
            path = _destination(release)
            if _complete(path, release):
                return path
    except (OSError, importlib.metadata.PackageNotFoundError):
        pass
    return None


MODEL_MISSING = (
    "Presidio is installed but its English model is missing; run petasos scanner prepare presidio."
)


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


def prepare_presidio(
    context: PrepareContext,
    *,
    releases: tuple[ModelRelease, ...] = RELEASES,
    open_url: Callable[[Request], Any] = open_https,
    validate: Callable[[Path], None] = _validate_model,
) -> PrepareResult:
    """Resume, verify, unpack and validate the matching English model explicitly."""
    retry = context.retry_command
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
            if _complete(path, release) and _loads(path, validate):
                # Left behind when a setup stopped between publishing and cleanup.
                archive.unlink(missing_ok=True)
                return PrepareResult("ready", "Presidio's English model is ready.")
            if path.exists():
                # Never load or merge a directory that is partial or does not load.
                shutil.rmtree(path)
            if not archive.is_file():
                context.say(
                    "Downloading Presidio's English model, several hundred megabytes. "
                    "This can take a few minutes."
                )
            fetch_verified(release.url, release.sha256, archive, open_url=open_url)
            unpack_model(archive, path, release.prefix, release.sha256, validate=validate)
            # The published directory is the copy that is used; the archive would
            # only double the space the model takes.
            archive.unlink(missing_ok=True)
        return PrepareResult("ready", "Presidio's English model is ready.")
    except KeyboardInterrupt:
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
    except (TimeoutError, urllib.error.URLError, http.client.HTTPException, ConnectionError):
        return PrepareResult(
            "offline",
            f"The English model download is offline or timed out; run {retry} to resume.",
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


__all__ = ["MODEL_MISSING", "prepare_presidio", "prepared_model"]
