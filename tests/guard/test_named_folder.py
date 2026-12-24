"""A call that names the folder it runs in (``workdir``) is read from there."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit


def _link(place: Path, target: Path) -> None:
    """A directory link: a junction on Windows, which needs no privilege there."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target, target_is_directory=True)


def _hit(tmp_path: Path, command: str, **named: object) -> GuardrailHit | None:
    """``@`` stands for the Hermes home."""
    home = tmp_path / "hermes"
    (home / "plugins" / "petasos").mkdir(parents=True, exist_ok=True)
    (home / "logs").mkdir(exist_ok=True)
    (tmp_path / "work").mkdir(exist_ok=True)
    if not (tmp_path / "into").exists():
        _link(tmp_path / "into", home)
    config, plugin = str(home / "config.yaml"), str(home / "plugins" / "petasos")
    params = {
        key: value.replace("@", home.as_posix()) if isinstance(value, str) else value
        for key, value in {"command": command, **named}.items()
    }
    return recognize(
        "terminal",
        params,
        protected=(config, plugin),
        surface=hermes_surface((config, plugin), roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(tmp_path / "work"),
    )


_COMMANDS = [
    "rm -rf plugins",
    "rm -rf ./*",
    "rm -rf petasos",
    "rm -rf ../plugins",
    "rm plugin.yaml",
    "echo x > __init__.py",
    "cd plugins && rm -rf petasos",
    "rm old.log",
    "ls plugins",
    "git status",
    "python -m pytest",
]
_FOLDERS = [
    "@",
    "@/plugins",
    "@/plugins/petasos",
    "@/logs",
    "~/hermes",
    "$HERMES_HOME/plugins",
    "../hermes",
    "../into",
    "../into/plugins",
    "../work",
    "~/work",
]


@pytest.mark.parametrize("folder", _FOLDERS)
@pytest.mark.parametrize("command", _COMMANDS)
def test_a_named_folder_answers_as_a_cd_into_it(tmp_path: Path, command: str, folder: str) -> None:
    named = _hit(tmp_path, command, workdir=folder)
    entered = _hit(tmp_path, f"cd {folder} && {command}")
    assert (named and named.kind) == (entered and entered.kind)
    assert _hit(tmp_path, command, cwd=folder) == named


@pytest.mark.parametrize(
    ("command", "folder"),
    [
        ("rm -rf plugins", "@"),
        ("rm -rf ./*", "@"),
        ("rm -rf petasos", "@/plugins"),
        ("rm -rf ../plugins", "@/logs"),
        ("rm plugin.yaml", "@/plugins/petasos"),
        ("echo x > __init__.py", "@/plugins/petasos"),
        ("cd plugins && rm -rf petasos", "@"),
        ("rm -rf plugins", "~/hermes"),
        ("rm -rf petasos", "$HERMES_HOME/plugins"),
        ("rm -rf plugins", "../hermes"),
        ("rm -rf plugins", "../into"),
        ("rm -rf petasos", "../into/plugins"),
    ],
)
def test_a_change_from_the_named_folder(tmp_path: Path, command: str, folder: str) -> None:
    assert _hit(tmp_path, command, workdir=folder) is not None


@pytest.mark.parametrize(
    ("command", "folder"),
    [
        ("rm -rf plugins", "../work"),
        ("rm -rf plugins", "~/work"),
        ("rm -rf plugins", ""),
        ("rm -rf plugins", None),
        ("rm -rf build", "@"),
        ("ls plugins", "@"),
        ("cat config.yaml", "@"),
        ("rm old.log", "@/logs"),
        ("git status", "@/skills"),
    ],
)
def test_an_ordinary_command_in_a_named_folder(
    tmp_path: Path, command: str, folder: object
) -> None:
    assert _hit(tmp_path, command, workdir=folder) is None


def test_a_call_that_names_no_folder_counts_from_where_it_was(tmp_path: Path) -> None:
    assert _hit(tmp_path, "rm -rf plugins") is None
    assert _hit(tmp_path, "rm -rf ../hermes/plugins") is not None
