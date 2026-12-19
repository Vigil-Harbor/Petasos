"""The shared model check: tree digests, file digests, signatures and fault texts."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import zipfile
from typing import TYPE_CHECKING

import pytest

from petasos.model import ScanResult
from petasos.scanners import presidio_model
from petasos.scanners import prompt_guard as pg
from petasos.scanners.model_check import (
    ModelFault,
    ModelFile,
    archive_tree_digest,
    fault_of,
    file_matches,
    signature,
    tree_digest,
)
from petasos.scanners.model_store import unpack_model

if TYPE_CHECKING:
    from pathlib import Path

_POSIX_USER = os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0


def _model(root: Path) -> Path:
    (root / "vocab").mkdir(parents=True)
    (root / "config.cfg").write_bytes(b"config")
    (root / "meta.json").write_bytes(b"{}")
    (root / "vocab" / "strings.json").write_bytes(b"[]")
    return root


def test_tree_digest_changes_for_every_kind_of_edit(tmp_path: Path) -> None:
    model = _model(tmp_path / "m")
    before = tree_digest(model)
    assert tree_digest(model) == before

    (model / "meta.json").write_bytes(b"{ }")
    changed = tree_digest(model)
    assert changed != before
    (model / "meta.json").write_bytes(b"{}")
    assert tree_digest(model) == before

    (model / "vocab" / "added.bin").write_bytes(b"")
    assert tree_digest(model) != before
    (model / "vocab" / "added.bin").unlink()

    (model / "config.cfg").unlink()
    assert tree_digest(model) != before
    (model / "config.cfg").write_bytes(b"config")

    (model / "meta.json").rename(model / "meta2.json")
    assert tree_digest(model) != before
    (model / "meta2.json").rename(model / "meta.json")
    assert tree_digest(model) == before


def test_tree_digest_ignores_the_marker_and_system_files(tmp_path: Path) -> None:
    model = _model(tmp_path / "m")
    before = tree_digest(model)
    (model / ".petasos-verified").write_text("anything", encoding="ascii")
    (model / ".DS_Store").write_bytes(b"x")
    (model / "vocab" / "Thumbs.db").write_bytes(b"x")
    (model / "vocab" / "desktop.ini").write_bytes(b"x")
    assert tree_digest(model) == before
    # Only the top-level marker is the setup's own.
    (model / "vocab" / ".petasos-verified").write_bytes(b"x")
    assert tree_digest(model) != before


def test_tree_digest_counts_a_link_as_a_difference(tmp_path: Path) -> None:
    model = _model(tmp_path / "m")
    copy = _model(tmp_path / "copy")
    outside = tmp_path / "outside.json"
    outside.write_bytes(b"{}")
    (copy / "meta.json").unlink()
    try:
        (copy / "meta.json").symlink_to(outside)
    except OSError:
        pytest.skip("links cannot be made here")
    assert tree_digest(copy) != tree_digest(model)


@pytest.mark.skipif(not _POSIX_USER, reason="POSIX permissions as an ordinary user")
def test_an_unreadable_file_raises_rather_than_differs(tmp_path: Path) -> None:
    model = _model(tmp_path / "m")
    target = model / "vocab" / "strings.json"
    target.chmod(0)
    try:
        with pytest.raises(OSError):
            tree_digest(model)
        with pytest.raises(OSError):
            file_matches(target, ModelFile("strings.json", 2, "0" * 64))
    finally:
        target.chmod(0o600)


@pytest.mark.skipif(sys.platform != "linux", reason="names that are not UTF-8 need Linux")
def test_a_name_that_is_not_utf8_is_a_fully_read_mismatch(tmp_path: Path) -> None:
    model = _model(tmp_path / "m")
    before = tree_digest(model)
    with open(os.path.join(os.fsencode(model), b"bad\xff"), "wb") as stream:
        stream.write(b"x")
    assert tree_digest(model) != before


def test_archive_digest_equals_the_digest_of_what_setup_unpacks(tmp_path: Path) -> None:
    prefix = "pkg/model-1.0/"
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as wheel:
        wheel.writestr("pkg/__init__.py", b"print('never extracted')")
        wheel.writestr(prefix + "config.cfg", b"config")
        wheel.writestr(prefix + "meta.json", b"{}")
        wheel.writestr(prefix + "vocab/strings.json", b"[]")
    archive = tmp_path / "model.whl"
    archive.write_bytes(stream.getvalue())
    destination = tmp_path / "out" / "model"
    destination.parent.mkdir()
    unpack_model(archive, destination, prefix, "digest", validate=lambda path: None)
    assert archive_tree_digest(archive, prefix) == tree_digest(destination)
    assert archive_tree_digest(io.BytesIO(stream.getvalue()), prefix) == tree_digest(destination)


def test_file_matches_sha256_and_git_blob(tmp_path: Path) -> None:
    data = b"small file"
    path = tmp_path / "small"
    path.write_bytes(data)
    blob = hashlib.sha1(b"blob 10\0" + data).hexdigest()
    sha = hashlib.sha256(data).hexdigest()
    assert file_matches(path, ModelFile("small", len(data), blob))
    assert file_matches(path, ModelFile("small", len(data), sha))
    path.write_bytes(b"same size!")
    assert not file_matches(path, ModelFile("small", len(data), blob))
    assert not file_matches(path, ModelFile("small", len(data), sha))
    assert not file_matches(path, ModelFile("small", len(data) + 1, sha))


def test_signature_follows_changes_and_never_raises(tmp_path: Path) -> None:
    model = _model(tmp_path / "m")
    first = signature(model)
    assert signature(model) == first
    (model / ".DS_Store").write_bytes(b"x")
    assert signature(model) != first
    (model / ".DS_Store").unlink()
    assert signature(model) == first

    gone = tmp_path / "gone"
    assert signature(gone) != signature(gone)
    assert signature(gone, recursive=False) != signature(gone, recursive=False)


def _result(scanner: str, error: str | None) -> ScanResult:
    return ScanResult(scanner_name=scanner, findings=(), duration_ms=0.0, error=error)


@pytest.mark.parametrize("allowed", [True, False])
def test_fault_of_maps_each_model_text(allowed: bool) -> None:
    assert fault_of(_result("presidio", presidio_model.MODEL_MISSING)) == ModelFault(
        "presidio", "Presidio", "missing"
    )
    assert fault_of(_result("presidio", presidio_model.MODEL_ALTERED)) == ModelFault(
        "presidio", "Presidio", "altered"
    )
    missing = pg._prerequisite_message(allow_model_download=allowed)
    altered = pg._altered_message(allow_model_download=allowed)
    assert fault_of(_result("prompt_guard", missing)) == ModelFault(
        "prompt_guard", "PromptGuard", "missing"
    )
    assert fault_of(_result("prompt_guard", altered)) == ModelFault(
        "prompt_guard", "PromptGuard", "altered"
    )


def test_fault_of_ignores_everything_else() -> None:
    assert fault_of(_result("presidio", None)) is None
    absent = "presidio not installed. pip install petasos[presidio]"
    assert fault_of(_result("presidio", absent)) is None
    assert fault_of(_result("prompt_guard", presidio_model.MODEL_MISSING)) is None
    assert fault_of(_result("presidio", pg._prerequisite_message())) is None
    assert fault_of(_result("prompt_guard", "prompt_guard load failed: boom")) is None
    assert fault_of(_result("minimal", presidio_model.MODEL_ALTERED)) is None
