"""No test may see the Hermes installation of the account that runs it."""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

import pytest

from tests.conftest import drop_hermes_folders_from_path, drop_inherited_hermes_variables

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def _plant(folder: Path) -> str:
    """A folder that holds a stand-in for the ``uv`` Hermes ships."""
    folder.mkdir(parents=True)
    program = folder / ("uv.exe" if os.name == "nt" else "uv")
    program.write_bytes(b"")
    program.chmod(0o755)
    return str(folder)


@pytest.fixture(scope="module", autouse=True)
def hermes_first_on_path(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Put a Hermes ``bin`` folder first on ``PATH`` before any test's own setup runs."""
    planted = _plant(tmp_path_factory.mktemp("machine") / "hermes" / "bin")
    with pytest.MonkeyPatch.context() as machine:
        machine.setenv("PATH", planted, prepend=os.pathsep)
        assert os.path.dirname(shutil.which("uv") or "") == planted
        yield planted


def test_inherited_hermes_variables_are_dropped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "a-real-looking-home"))
    monkeypatch.setenv("HERMES_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(tmp_path / "models"))

    drop_inherited_hermes_variables(monkeypatch)

    assert "HERMES_HOME" not in os.environ
    assert "HERMES_RUNTIME_DIR" not in os.environ
    assert os.environ["PETASOS_MODEL_DIR"] == str(tmp_path / "models")


def test_a_test_starts_without_a_hermes_home() -> None:
    assert [name for name in os.environ if name.upper().startswith("HERMES_")] == []


def test_a_test_does_not_find_the_programs_hermes_ships(hermes_first_on_path: str) -> None:
    assert hermes_first_on_path not in os.environ["PATH"].split(os.pathsep)
    assert os.path.dirname(shutil.which("uv") or "") != hermes_first_on_path


def test_every_hermes_folder_leaves_path_and_the_rest_keeps_its_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home, named = tmp_path / "account", tmp_path / "named"
    local = home / "AppData" / "Local"
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("HERMES_HOME", str(named))
    hermes = [
        home / ".hermes" / "hermes-agent" / "venv" / "bin",
        local / "hermes" / "git" / "cmd",
        named / "node",
        tmp_path / "opt" / "hermes" / "bin",
        tmp_path / "opt" / ".hermes" / "bin",
    ]
    others = [
        tmp_path / "opt" / "bin",
        home / ".hermes-notes" / "bin",
        tmp_path / "hermes" / "checkout" / ".venv" / "bin",
        home / ".local" / "bin",
    ]
    mixed = [others[0], *hermes[:2], others[1], *hermes[2:], *others[2:]]
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, mixed)))

    drop_hermes_folders_from_path(monkeypatch)

    assert os.environ["PATH"].split(os.pathsep) == [str(folder) for folder in others]
