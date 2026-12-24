"""A failed install or dependency save leaves each existing file intact."""

import os
from pathlib import Path

import pytest

from petasos.hermes import install, wheel
from petasos.hermes.scanners_cmd import change_scanner
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
@pytest.mark.parametrize("operation", ["install", "scanner"])
def test_unwritable_plugin_directory_is_a_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    home = tmp_path / "profile"
    target = home / "plugins" / "petasos"
    target.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(home))
    manifest = target / "plugin.yaml"
    manifest.write_text("name: petasos\n")
    project = target / "pyproject.toml"
    project.write_text('dependencies = ["petasos==0.5.0"]\n')
    source = target / "wheels" / wheel.wheel_filename()
    source.parent.mkdir()
    source.write_bytes(b"wheel")
    monkeypatch.setattr(install, "place_wheel", lambda directory: (source, ""))
    before = {path: path.read_bytes() for path in (manifest, project)}
    target.chmod(0o555)
    for path in before:
        path.chmod(0o444)
    try:
        if operation == "install":
            result = install.install_plugin(
                home,
                home_reason="explicit",
                dry_run=False,
                force=False,
                released=False,
                run=False,
                color=False,
            )
            text, code = result.text, result.exit_code
        else:
            text, code = change_scanner(home, "presidio", present=True)
        assert code == 2
        assert len(text.splitlines()) == 1
        assert "could not" in text.lower()
        assert {path: path.read_bytes() for path in before} == before
    finally:
        target.chmod(0o755)
        for path in before:
            path.chmod(0o644)


@pytest.mark.parametrize("operation", ["install", "scanner", "wheel"])
def test_flush_failure_does_not_publish_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    home = tmp_path / "profile"
    target = home / "plugins" / "petasos"
    target.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(home))
    manifest = target / "plugin.yaml"
    manifest.write_text("name: petasos\n")
    project = target / "pyproject.toml"
    project.write_text('dependencies = ["petasos==0.5.0"]\n')
    source = tmp_path / wheel.wheel_filename()
    source.write_bytes(b"wheel")
    monkeypatch.setattr(wheel, "_wheel_bytes", lambda: (source.read_bytes(), ""))

    def full_disk(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", full_disk)
    if operation == "wheel":
        with pytest.raises(OSError, match="disk full"):
            wheel.place_wheel(target / "wheels")
        assert not list((target / "wheels").glob("*/*.whl"))
    else:
        if operation == "install":
            # Reach the manifest write independently of wheel placement.
            placed = target / "wheels" / source.name
            placed.parent.mkdir()
            placed.write_bytes(b"wheel")
            monkeypatch.setattr(install, "place_wheel", lambda directory: (placed, ""))
            result = install.install_plugin(
                home,
                home_reason="explicit",
                dry_run=False,
                force=False,
                released=False,
                run=False,
                color=False,
            )
            text, code = result.text, result.exit_code
        else:
            text, code = change_scanner(home, "presidio", present=True)
        assert code == 2 and "disk full" in text and len(text.splitlines()) == 1
    assert manifest.read_text() == "name: petasos\n"
    assert project.read_text() == 'dependencies = ["petasos==0.5.0"]\n'
    assert not list(target.glob(".plugin.yaml-*"))
    assert not list(target.glob(".pyproject.toml-*"))
