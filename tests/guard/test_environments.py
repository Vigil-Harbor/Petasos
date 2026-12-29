"""The environment rule: an installer aimed at a protected Python environment.

Each case runs with the environment's ``bin/python`` as a link to an
interpreter outside it, as a uv environment has it, and as a plain file
inside it. Links are skipped where they cannot be made.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from petasos.guard.bounds import _PATH_BUDGET, _TOO_LONG, UNREAD_KIND
from petasos.guard.guardrail import recognize
from petasos.guard.surface import GuardrailHit, GuardrailSurface

if TYPE_CHECKING:
    from pathlib import Path


@dataclass
class Layout:
    root: Path
    env: Path
    linked: Path
    model: Path
    surface: GuardrailSurface
    plain: bool


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("links cannot be made here")


@pytest.fixture(params=["linked-python", "plain-python"])
def layout(request: pytest.FixtureRequest, tmp_path: Path) -> Layout:
    root = tmp_path.resolve()
    env = root / "venv"
    (env / "bin").mkdir(parents=True)
    (env / "lib").mkdir()
    (env / "pyvenv.cfg").write_text("", encoding="utf-8")
    (env / "bin" / "pip").write_text("", encoding="utf-8")
    plain = request.param == "plain-python"
    if plain:
        (env / "bin" / "python").write_text("", encoding="utf-8")
    else:
        interpreter = root / "interpreters" / "python3.12"
        interpreter.parent.mkdir()
        interpreter.write_text("", encoding="utf-8")
        _symlink(env / "bin" / "python", interpreter)
    linked = root / "alias"
    _symlink(linked, env)
    model = root / "models"
    model.mkdir()
    folders = frozenset({str(env), str(model)})
    surface = GuardrailSurface(
        paths={"package": folders}, roots=folders, environments=frozenset({str(env)})
    )
    return Layout(root, env, linked, model, surface, plain)


def _hit(layout: Layout, command: str) -> GuardrailHit | None:
    return recognize(
        "terminal", {"command": command}, surface=layout.surface, cwd=str(layout.root)
    )


def _changes(layout: Layout, command: str) -> bool:
    hit = _hit(layout, command)
    return hit is not None and hit.kind == "package"


def _change_forms(env: str) -> list[str]:
    return [
        # The program word.
        f"{env}/bin/pip install x",
        f"{env}/bin/python -m pip install x",
        f"{env}/bin/python -m uv pip sync r.txt",
        f"sh -c '{env}/bin/pip install x'",
        f"sudo {env}/bin/pip install x",
        # --python and -p.
        f"uv pip install --python {env}/bin/python x",
        f"uv pip install --python={env}/bin/python x",
        f"uv pip install -p {env}/bin/python x",
        f"pip --python {env}/bin/python install x",
        f"uv run --python {env}/bin/python x.py",
        # An assignment in front of the command.
        f"VIRTUAL_ENV={env} uv pip install x",
        f"env VIRTUAL_ENV={env} uv pip install x",
        f"UV_PROJECT_ENVIRONMENT={env} uv sync",
        f"PIP_TARGET={env}/lib pip install x",
        f"PATH={env}/bin:$PATH pip install x",
    ]


def test_each_form_aimed_at_the_environment_is_a_change(layout: Layout) -> None:
    # Forward slashes: a shell drops an unquoted backslash on Windows too.
    for command in _change_forms(layout.env.as_posix()):
        assert _changes(layout, command), command


def test_each_form_through_a_linked_folder_is_a_change(layout: Layout) -> None:
    linked = layout.linked.as_posix()
    for command in (
        f"{linked}/bin/pip install x",
        f"uv pip install --python {linked}/bin/python x",
        f"VIRTUAL_ENV={linked} uv pip install x",
    ):
        assert _changes(layout, command), command


def test_a_bare_relative_folder_is_read_like_one_with_a_separator(layout: Layout) -> None:
    name = layout.env.name
    for value in (name, f"./{name}"):
        assert _changes(layout, f"UV_PROJECT_ENVIRONMENT={value} uv sync"), value
        assert _changes(layout, f"uv pip install --python {value} x"), value
    for command in (
        "UV_PROJECT_ENVIRONMENT=other uv sync",
        "uv pip install --python 3.12 x",
        "PIP_NO_INPUT=1 pip install x",
        "PATH= pip install x",
    ):
        assert _hit(layout, command) is None, command


def test_read_only_and_unaimed_commands_are_free(layout: Layout) -> None:
    env = layout.env.as_posix()
    free = [
        f"{env}/bin/pip list",
        f"{env}/bin/pip -q list",
        f"{env}/bin/pip -q show x",
        f"{env}/bin/pip --version",
        f"{env}/bin/python -m pip list",
        f"VIRTUAL_ENV={env} uv pip list",
        f"{env}/bin/python -m petasos scanner prepare presidio",
        "pip install x",
        f"cd {env} && pip install x",
        f"VIRTUAL_ENV={layout.root.as_posix()}/other uv pip install x",
        f"{layout.model.as_posix()}/bin/pip install x",
    ]
    for command in free:
        assert _hit(layout, command) is None, command


def test_listing_a_named_environment_is_free(layout: Layout) -> None:
    env = layout.env.as_posix()
    for command in (
        f"uv pip list --python {env}",
        f"uv pip list --python={env}",
        f"uv pip list -p{env}/bin/python",
        f"uv pip list -p {env}",
        f"uv pip tree -p {env}/bin/python",
        f"uv pip -p {env} --quiet freeze",
        f"uv --offline pip show x --python {env}/bin/python",
        f"nice uv pip check --python {env} | head",
        f"pip --python {env}/bin/python list",
        f"pip --no-color --python={env}/bin/python show x",
        f"python -m pip --python {env}/bin/python list",
    ):
        assert _hit(layout, command) is None, command


def test_a_listing_that_writes_into_the_environment_is_a_change(layout: Layout) -> None:
    env = layout.env.as_posix()
    for command in (
        f"uv pip list --python {env} > {env}/pyvenv.cfg",
        f"pip --python {env}/bin/python list --log {env}/pyvenv.cfg",
        f"uv pip compile r.in --python {env} -o {env}/pyvenv.cfg",
        f"pip download x --python {env} -d {env}",
        # ``list`` is the value of an option here, and the verb comes later.
        f"pip --log list --python {env} install x",
        f"uv pip --cache-dir list install x --python {env}",
        f"uv pip list --python {env}; uv pip install x --python {env}",
    ):
        assert _changes(layout, command), command


def test_a_path_list_beyond_the_budget_is_too_long(layout: Layout) -> None:
    value = "/" + "x" * (_PATH_BUDGET + 1)
    hit = _hit(layout, f"PATH={value}:{layout.env.as_posix()}/bin pip install x")
    assert hit == GuardrailHit(UNREAD_KIND, _TOO_LONG)


def test_no_environments_means_no_rule(layout: Layout) -> None:
    surface = GuardrailSurface()
    command = f"VIRTUAL_ENV={layout.env.as_posix()} uv pip install x"
    assert recognize("terminal", {"command": command}, surface=surface) is None
