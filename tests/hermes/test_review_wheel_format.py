"""Installed-file wheels have safe members and a standards-shaped RECORD."""

import base64
import csv
import hashlib
import importlib.metadata
import io
import zipfile
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from petasos.hermes.wheel import _pack_installed
from tests.hermes.test_review_install_support import isolated_home as isolated_home


def test_fallback_wheel_has_valid_hashes_and_no_install_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = "petasos-0.5.0.dist-info"
    payload = {
        "petasos/__init__.py": b"version = 'example'\n",
        "petasos/comma,name.py": b"pass\n",
        f"{info}/METADATA": b"Metadata-Version: 2.1\nName: petasos\nVersion: 0.5.0\n",
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": b"[console_scripts]\npetasos = petasos.cli:main\n",
        f"{info}/RECORD": b"old record",
        f"{info}/INSTALLER": b"uv",
        f"{info}/REQUESTED": b"",
        f"{info}/direct_url.json": b"{}",
        f"{info}/uv_cache.json": b"{}",
        f"{info}/uv_build.json": b"{}",
        "petasos/__pycache__/__init__.cpython-311.pyc": b"made by one Python",
        "../../../bin/petasos": b"#!/source/python\n",
        "/absolute.py": b"escape",
        "petasos/../../outside.py": b"escape",
        "..\\outside.py": b"escape",
    }
    sources = {}
    for index, (name, data) in enumerate(payload.items()):
        path = tmp_path / f"input-{index}"
        path.write_bytes(data)
        sources[name] = path
    dist = SimpleNamespace(
        files=[importlib.metadata.PackagePath(name) for name in payload],
        locate_file=lambda entry: sources[entry.as_posix()],
    )
    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: dist)
    target = tmp_path / "output.whl"
    assert _pack_installed(target)
    with zipfile.ZipFile(target) as archive:
        names = set(archive.namelist())
        assert names == {
            "petasos/__init__.py",
            "petasos/comma,name.py",
            f"{info}/METADATA",
            f"{info}/WHEEL",
            f"{info}/entry_points.txt",
            f"{info}/RECORD",
        }
        rows = list(csv.reader(io.StringIO(archive.read(f"{info}/RECORD").decode())))
        assert {row[0] for row in rows} == names
        for name, checksum, size in rows:
            assert not PurePosixPath(name).is_absolute() and ".." not in PurePosixPath(name).parts
            if name.endswith("/RECORD"):
                assert checksum == size == ""
            else:
                data = archive.read(name)
                digest = base64.urlsafe_b64decode(checksum.removeprefix("sha256=") + "=")
                assert digest == hashlib.sha256(data).digest()
                assert int(size) == len(data)
