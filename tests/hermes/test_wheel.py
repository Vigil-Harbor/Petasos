"""Development wheels have immutable paths, including same-version builds."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import petasos
from petasos.hermes import wheel


def test_content_addressed_wheels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / wheel.wheel_filename()
    source.write_bytes(b"first build")
    monkeypatch.setattr(wheel, "_wheel_bytes", lambda: (source.read_bytes(), ""))
    directory = tmp_path / "wheels"
    first, problem = wheel.place_wheel(directory)
    assert not problem
    assert first == directory / hashlib.sha256(b"first build").hexdigest()[:16] / source.name
    stamp = first.stat().st_mtime_ns
    again, problem = wheel.place_wheel(directory)
    assert again == first and not problem
    assert first.stat().st_mtime_ns == stamp
    source.write_bytes(b"second build")
    second, problem = wheel.place_wheel(directory)
    assert second is not None and second != first and not problem
    assert first.read_bytes() == b"first build"
    assert second.read_bytes() == b"second build"


@pytest.mark.parametrize("record", ["another checkout", "a wheel"])
def test_the_wheel_is_built_from_the_code_that_is_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record: str
) -> None:
    """Started in one checkout with another installed, both halves must be the first one's."""
    other = tmp_path / "other"
    other.mkdir()
    (other / "pyproject.toml").write_text('[project]\nname = "petasos"\n', encoding="utf-8")
    packed = other / wheel.wheel_filename()
    packed.write_bytes(b"an older build")
    said = (
        {"url": other.as_uri(), "dir_info": {"editable": True}}
        if record == "another checkout"
        else {"url": packed.as_uri(), "archive_info": {}}
    )
    monkeypatch.setattr(
        importlib.metadata,
        "distribution",
        lambda _name: SimpleNamespace(read_text=lambda _file: json.dumps(said)),
    )
    built: list[Path] = []

    def build(root: Path) -> tuple[Path | None, str]:
        built.append(root)
        return None, "stopped here"

    monkeypatch.setattr(wheel, "_build", build)
    assert wheel.place_wheel(tmp_path / "wheels") == (None, "stopped here")
    assert built == [Path(petasos.__file__).resolve().parents[1]]


@pytest.mark.parametrize("gone", [False, True])
def test_a_wheel_replaced_after_the_install_is_not_the_installed_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gone: bool
) -> None:
    """The new one lacks a file, so every file it has is still among the installed ones."""
    site = tmp_path / "site"
    names = ("petasos/model.py", "petasos/tab.js", "petasos-0.dist-info/METADATA")
    for name in names:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_bytes(name.encode())
    replaced = tmp_path / wheel.wheel_filename()
    with zipfile.ZipFile(replaced, "w") as archive:
        for name in (names[0], names[2]):
            archive.writestr(name, name)
    said = json.dumps({"url": replaced.as_uri(), "archive_info": {}})
    dist = SimpleNamespace(
        files=[importlib.metadata.PackagePath(name) for name in names],
        locate_file=lambda entry: site / entry,
        read_text=lambda _name: said,
    )
    monkeypatch.setattr(wheel, "_source_root", lambda: None)
    monkeypatch.setattr(importlib.metadata, "distribution", lambda _name: dist)
    if gone:
        (site / names[1]).unlink()
    placed, problem = wheel.place_wheel(tmp_path / "wheels")
    if gone:
        assert placed is None and "installed files are missing" in problem
        return
    assert placed is not None
    with zipfile.ZipFile(placed) as archive:
        assert set(names) < set(archive.namelist())


def test_repacked_wheel_is_repeatable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The installed files also produce stable bytes and paths."""
    monkeypatch.setattr(wheel, "_source_root", lambda: None)
    first, problem = wheel.place_wheel(tmp_path)
    assert first is not None and not problem
    stamp = first.stat().st_mtime_ns
    again, problem = wheel.place_wheel(tmp_path)
    assert again == first and not problem
    assert first.stat().st_mtime_ns == stamp


def test_pruning_skips_a_wheel_it_cannot_remove(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = tmp_path / "wheels" / "aaaa" / "petasos-0.4.0-py3-none-any.whl"
    old = tmp_path / "wheels" / "bbbb" / "petasos-0.4.0-py3-none-any.whl"
    for path in (current, old):
        path.parent.mkdir(parents=True)
        path.write_bytes(path.parent.name.encode())
    real_unlink = Path.unlink

    def refuse(self: Path, missing_ok: bool = False) -> None:
        if self == old:
            raise PermissionError(self)
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refuse)
    wheel.prune_wheels(current, directories=[tmp_path / "wheels"])
    assert current.is_file()
    assert old.is_file()


def test_pruning_keeps_the_declared_flat_wheel(tmp_path: Path) -> None:
    directory = tmp_path / "wheels"
    directory.mkdir()
    current = directory / wheel.wheel_filename()
    current.write_bytes(b"current")
    old = directory / "old" / wheel.wheel_filename()
    old.parent.mkdir()
    old.write_bytes(b"old")
    wheel.prune_wheels(current, directories=[tmp_path / "wheels"])
    assert current.read_bytes() == b"current"
    assert not old.exists()


def test_pruning_keeps_a_build_another_profile_names(tmp_path: Path) -> None:
    current, named, old = (
        tmp_path / each / wheel.wheel_filename() for each in ("current", "named", "old")
    )
    for path in (current, named, old):
        path.parent.mkdir()
        path.write_bytes(path.parent.name.encode())
    wheel.prune_wheels(current, directories=[tmp_path], keep=[named])
    assert current.is_file() and named.is_file() and not old.exists()


def test_pruning_does_not_follow_symlinks_outside_the_plugin(tmp_path: Path) -> None:
    directory = tmp_path / "plugin" / "wheels"
    current = directory / "current" / wheel.wheel_filename()
    current.parent.mkdir(parents=True)
    current.write_bytes(b"current")
    shared = tmp_path / "shared"
    shared.mkdir()
    other = shared / wheel.wheel_filename()
    other.write_bytes(b"other")
    try:
        (directory / "linked").symlink_to(shared, target_is_directory=True)
    except OSError:
        pytest.skip("symlink not permitted")
    wheel.prune_wheels(current, directories=[directory])
    assert other.read_bytes() == b"other"
    assert current.read_bytes() == b"current"
    # The wheel directory itself may also have been redirected.
    external_plugin = tmp_path / "external-plugin"
    external_plugin.mkdir()
    (external_plugin / "wheels").symlink_to(directory, target_is_directory=True)
    wheel.prune_wheels(current, directories=[external_plugin / "wheels"])
    assert other.read_bytes() == b"other"
