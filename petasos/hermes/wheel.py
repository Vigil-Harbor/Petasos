"""Produce the Petasos wheel Hermes's package manager can install.

The public package index may already have this version number for a different
build. A development install therefore hands Hermes a file, not a name to
look up.
"""

from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import importlib.metadata
import io
import json
import shutil
import subprocess
import tempfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING

import petasos
from petasos.hermes.environment import file_url_path
from petasos.hermes.file_write import atomic_write
from petasos.hermes.target import profile_home

if TYPE_CHECKING:
    from collections.abc import Iterable

_WHEEL_NAME = f"petasos-{petasos.__version__}-py3-none-any.whl"


def wheel_filename() -> str:
    """The file name of a wheel built from this version."""
    return _WHEEL_NAME


def shared_wheels(home: Path) -> Path:
    """Where every profile of this Hermes finds the wheel of a development install.

    Hermes gives all of them one environment, and its package manager takes one
    source for a package. Hermes copies each plugin directory before it
    resolves, so a wheel kept inside one would be a different source for every
    profile, and the second profile would be refused.
    """
    return profile_home(home, "default") / "petasos-wheels"


def place_wheel(directory: Path) -> tuple[Path | None, str]:
    """Put this Petasos's wheel in ``directory`` and return its path.

    The second value is a sentence when no wheel could be produced. ``directory``
    is created when a wheel is written. An existing file with the same bytes is
    left in place.
    """
    source = _existing_wheel()
    if source is not None:
        return _copy(source, directory), ""
    root = _source_root()
    if root is not None:
        built, problem = _build(root)
        if built is not None:
            try:
                return _copy(built, directory), ""
            finally:
                shutil.rmtree(built.parent, ignore_errors=True)
        return None, problem
    with tempfile.TemporaryDirectory(prefix="petasos-wheel-") as staging:
        packed = Path(staging) / wheel_filename()
        if _pack_installed(packed):
            return _copy(packed, directory), ""
    return None, (
        "This command could not find a wheel of this Petasos to give to Hermes. "
        "Install Petasos from a checkout, then run it again."
    )


def _copy(source: Path, directory: Path) -> Path:
    data = source.read_bytes()
    target = directory / hashlib.sha256(data).hexdigest()[:16] / wheel_filename()
    if target.is_file():
        try:
            if target.read_bytes() == data:
                return target
        except OSError:
            pass
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, data)
    return target


def wheel_source(project: Path) -> Path | None:
    """The local Petasos wheel named by a plugin's uv source, when present."""
    try:
        document = tomllib.loads(project.read_text(encoding="utf-8"))
        source = document["tool"]["uv"]["sources"]["petasos"]["path"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(source, str) or not source.endswith(".whl"):
        return None
    return project.parent / source


def prune_wheels(current: Path, *, directories: Iterable[Path], keep: Iterable[Path] = ()) -> None:
    """Remove the builds in Petasos's own wheel ``directories`` that nothing names.

    ``keep`` holds the wheels other profiles still name. A ``current`` outside
    every directory cannot authorize cleanup, including through a symlink.
    Such a source says nothing about who owns its siblings.
    """
    real = [each for each in directories if not each.is_symlink()]
    if not any(current.resolve().is_relative_to(each.resolve()) for each in real):
        return
    named = {path.resolve() for path in (current, *keep)}
    for directory in real:
        root = directory.resolve()
        for old in (*directory.glob("*/petasos-*.whl"), *directory.glob("petasos-*.whl")):
            if old.resolve() in named or not old.resolve().is_relative_to(root):
                continue
            with contextlib.suppress(OSError):
                old.unlink()
                if old.parent != directory and not any(old.parent.iterdir()):
                    old.parent.rmdir()


def _existing_wheel() -> Path | None:
    """The wheel file the running code was installed from, when it is still there."""
    if _source_root() is not None:
        return None
    try:
        dist = importlib.metadata.distribution("petasos")
        raw = dist.read_text("direct_url.json")
        installed = dist.read_text("RECORD") or ""
    except (importlib.metadata.PackageNotFoundError, OSError, UnicodeError):
        return None
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    url = payload.get("url") if isinstance(payload, dict) else None
    if not isinstance(url, str):
        return None
    path = file_url_path(url)
    if path is None or not path.is_file() or path.suffix != ".whl":
        return None
    return path if _holds(path, installed) else None


def _holds(wheel: Path, installed: str) -> bool:
    """True when ``wheel`` has the files that were installed.

    A later build of the same version can be at the same path. The plugin files
    come from the running code, so the wheel beside them has to as well.
    """
    try:
        with zipfile.ZipFile(wheel) as archive:
            names = [each for each in archive.namelist() if each.endswith(".dist-info/RECORD")]
            packed = archive.read(names[0]).decode("utf-8") if names else ""
    except (OSError, UnicodeError, zipfile.BadZipFile):
        return False
    # An installer adds rows of its own. RECORD's row has no digest.
    rows = [row for row in csv.reader(io.StringIO(packed)) if len(row) > 1 and row[1]]
    there = list(csv.reader(io.StringIO(installed)))
    return bool(rows) and all(row in there for row in rows)


def _source_root() -> Path | None:
    """The checkout this process is running from, or None for an installed copy.

    The running code decides, not the install record. ``python -m petasos``
    runs the checkout it is started in, whichever one that Python has
    installed, and the plugin files are written by the running code.
    """
    root = Path(petasos.__file__).resolve().parents[1]
    try:
        document = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    project = document.get("project")
    named = project.get("name") if isinstance(project, dict) else None
    return root if named == "petasos" else None


def _build(root: Path) -> tuple[Path | None, str]:
    uv = shutil.which("uv")
    if uv is None:
        return None, (
            "The uv build tool is not on PATH, so this command could not build a wheel. "
            "Install uv, then repeat this command."
        )
    staging = Path(tempfile.mkdtemp(prefix="petasos-wheel-"))
    try:
        completed = subprocess.run(
            [uv, "build", "--wheel", "--out-dir", str(staging), str(root)],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return None, f"The wheel build did not finish: {exc}"
    if completed.returncode != 0:
        shutil.rmtree(staging, ignore_errors=True)
        detail = (completed.stderr or completed.stdout).strip().splitlines()
        tail = detail[-1] if detail else "uv build failed"
        return None, f"The wheel build failed: {tail}"
    wheels = sorted(staging.glob("petasos-*.whl"))
    if not wheels:
        shutil.rmtree(staging, ignore_errors=True)
        return None, "The wheel build finished without producing a wheel."
    return wheels[-1], ""


def _pack_installed(target: Path) -> bool:
    """Zip the installed files when no checkout and no original wheel remain."""
    try:
        dist = importlib.metadata.distribution("petasos")
    except (importlib.metadata.PackageNotFoundError, OSError, UnicodeError):
        return False
    files = dist.files
    if not files:
        return False
    rows: list[tuple[str, str, str]] = []
    payload: list[tuple[str, bytes]] = []
    for entry in files:
        name = entry.as_posix()
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or PureWindowsPath(name).drive
            or ".." in path.parts
            or "\\" in name
            or "\x00" in name
        ):
            continue
        if ".dist-info/" in name and path.name in {
            "RECORD",
            "INSTALLER",
            "REQUESTED",
            "direct_url.json",
            "uv_cache.json",
            "uv_build.json",
        }:
            continue
        source = Path(str(dist.locate_file(entry)))
        if not source.is_file():
            continue
        data = source.read_bytes()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        payload.append((name, data))
        rows.append((name, f"sha256={digest}", str(len(data))))
    if not payload:
        return False
    info = next((name.split("/", 1)[0] for name, _ in payload if ".dist-info/" in name), "")
    if info == "":
        return False
    record_name = f"{info}/RECORD"
    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    writer.writerows((*rows, (record_name, "", "")))
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in payload:
            archive.writestr(zipfile.ZipInfo(name), data)
        archive.writestr(zipfile.ZipInfo(record_name), record.getvalue())
    return True
