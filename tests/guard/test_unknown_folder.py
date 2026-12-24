"""A folder nobody can name from the text of a call is not taken for another one."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.guard.bounds import UNREAD_KIND
from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit


def _hit(tmp_path: Path, cwd: str | None = None, **params: object) -> GuardrailHit | None:
    """``cwd`` is a folder of ``tmp_path``, or ``""`` when the host cannot say."""
    home = tmp_path / ".hermes"
    (home / "plugins" / "petasos").mkdir(parents=True, exist_ok=True)
    config, plugin = str(home / "config.yaml"), str(home / "plugins" / "petasos")
    return recognize(
        "terminal",
        params,
        protected=(config, plugin),
        surface=hermes_surface((config, plugin), roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=cwd and str(tmp_path / cwd) if cwd is not None else str(tmp_path / "work"),
    )


_WORKED_OUT = [
    "$NO_SUCH_FOLDER",
    "$NO_SUCH_FOLDER/hermes",
    "${NO_SUCH_FOLDER}/.hermes",
    "$(pwd)",
    "$(echo ~/.hermes)",
    "`pwd`",
    "~/$NAME",
]


@pytest.mark.parametrize("folder", _WORKED_OUT)
def test_a_folder_the_shell_works_out_is_unknown(tmp_path: Path, folder: str) -> None:
    for command in ("rm -rf plugins", "mv plugins old", "rm -rf ./plugins/petasos"):
        for hit in (
            _hit(tmp_path, command=command, workdir=folder),
            _hit(tmp_path, command=f"cd {folder} && {command}"),
            _hit(tmp_path, command=f'cd "{folder}"; {command}'),
            _hit(tmp_path, command=f"pushd {folder}; {command}; popd"),
        ):
            assert hit is not None and hit.kind == "plugin", command
    for command in ("mkdir plugins", "make plugins"):
        for hit in (
            _hit(tmp_path, command=command, workdir=folder),
            _hit(tmp_path, command=f"cd {folder} && {command}"),
        ):
            assert hit is not None and hit.kind == UNREAD_KIND, command
    for command in ("rm -rf build", "npm install", "ls plugins", "cat plugins/x", "git status"):
        assert _hit(tmp_path, command=command, workdir=folder) is None, command
        assert _hit(tmp_path, command=f"cd {folder} && {command}") is None, command


@pytest.mark.parametrize(
    "command",
    [
        "D=$(pwd); cd $D; rm -rf plugins",
        "for d in $(ls); do cd $d; rm -rf plugins; done",
        "f() { cd $1; rm -rf plugins; }; f x",
        "cd - && rm -rf plugins",
        'cd "$X/.hermes/plugins/petasos"; rm plugin.yaml',
        "env -C $X rm -rf plugins",
        'git -C "$X" rm -r plugins',
        'git -C "$X/sub" rm -r plugins',
        "env -C $X/sub rm -rf plugins",
        "cmd /c 'cd %X% && rmdir /s plugins'",
        "cmd /c 'cd /d @ && rmdir /s /q plugins'",
        "cmd /c 'chdir @ && rmdir /s /q plugins'",
        "pwsh -c 'cd $env:X; rm -r plugins'",
        "pwsh -c 'Set-Location @; Remove-Item -Recurse plugins'",
        "pwsh -c 'Set-Location -Path $x; Remove-Item -Recurse plugins'",
    ],
)
def test_every_way_into_an_unknown_folder(tmp_path: Path, command: str) -> None:
    """``Set-Location @`` is a control: it spells the home, so that folder is known."""
    home = (tmp_path / ".hermes").as_posix()
    assert _hit(tmp_path, command=command.replace("@", home)) is not None


@pytest.mark.parametrize(
    "command",
    [
        "cd $HOME/work && rm -rf plugins",
        "cd /tmp/x && cd - && rm -rf plugins",
        "cd ~/work && rm -rf plugins",
        "cmd /c 'cd /d C:/work && rmdir /s /q plugins'",
        "pwsh -c 'Set-Location C:/work; Remove-Item -Recurse plugins'",
    ],
)
def test_a_folder_the_text_names_is_known(tmp_path: Path, command: str) -> None:
    """Controls: these are quiet with and without the reading of unknown folders."""
    assert _hit(tmp_path, command=command) is None


@pytest.mark.parametrize("folder", ["", "  ", ["x"], 5, None])
def test_a_workdir_that_names_nothing_leaves_the_folder_of_the_call(
    tmp_path: Path, folder: object
) -> None:
    assert _hit(tmp_path, ".hermes", command="rm -rf plugins", workdir=folder) is not None
    assert _hit(tmp_path, "work", command="rm -rf plugins", workdir=folder) is None
    assert _hit(tmp_path, "", command="mkdir plugins", workdir=folder) is not None


def test_only_names_of_hermes_or_petasos_ask_in_a_folder_nobody_knows(tmp_path: Path) -> None:
    """A profile, a model and the settings files have names that any project may use."""
    home, hub = tmp_path / ".hermes", tmp_path / "hub"
    profile = home / "profiles" / "work"
    protected = (
        *(str(place / "plugins" / "petasos") for place in (home, profile)),
        str(home / "config.yaml"),
        str(home / "petasos-enforcement.jsonl"),
        str(tmp_path / "kept.txt"),
    )
    surface = hermes_surface(
        protected, roots=(str(home), str(hub)), packages=(str(hub / "model"),)
    )

    def asks(command: str) -> bool:
        params = {"command": f'cd "$X" && {command}'}
        # Nothing here names the home, so a plain name is not tried against it.
        environ = {"HOME": str(tmp_path / "nobody")}
        return bool(
            recognize("terminal", params, protected=protected, surface=surface, environ=environ)
        )

    for name in (
        ".hermes",
        "plugins",
        "petasos",
        "petasos-enforcement.jsonl",
        "profiles/work",
        "kept.txt",
    ):
        assert asks(f"rm -rf {name}"), name
    for name in ("config.yaml", "work", "profiles", "model", "hub", "profiles/other"):
        assert not asks(f"rm -rf {name}"), name
        assert not asks(f"make {name}"), name
    assert not asks("sed -i s/a/b/ config.yaml")


def test_many_unknown_folders_do_not_multiply_the_work(tmp_path: Path) -> None:
    moves = "".join(f"cd $A{n}/d{n}; " for n in range(40))
    assert _hit(tmp_path, command=moves + "ls") is None
    assert _hit(tmp_path, command=moves + "rm -rf plugins") is not None
