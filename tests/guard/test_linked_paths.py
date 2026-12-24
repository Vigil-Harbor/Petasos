"""A link inside a protected folder is part of it, wherever it leads."""

import os
import sys
from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface


def _link(place: Path, target: Path) -> None:
    """A directory link: a junction on Windows, which needs no privilege there."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target, target_is_directory=True)


@pytest.fixture
def layout(tmp_path: Path) -> Path:
    """An environment whose ``linked`` package, and a home whose ``plugins``, lead out."""
    packages = tmp_path / "env" / "site-packages"
    (packages / "real").mkdir(parents=True)
    (packages / "real" / "__init__.py").write_text("")
    cache = tmp_path / "cache" / "linked"
    (cache / "sub").mkdir(parents=True)
    (cache / "__init__.py").write_text("")
    _link(packages / "linked", cache)
    store = tmp_path / "store"
    (store / "petasos").mkdir(parents=True)
    (store / "other").mkdir()
    (tmp_path / "hermes").mkdir()
    _link(tmp_path / "hermes" / "plugins", store)
    (tmp_path / "hermes" / "config.yaml").write_text("")
    (tmp_path / "work").mkdir()
    _link(tmp_path / "work" / "outside", cache)
    return tmp_path


def _hit(layout: Path, tool: str, cwd: str = "work", **params: object) -> GuardrailHit | None:
    home = layout / "hermes"
    environment = str(layout / "env")
    return recognize(
        tool,
        {
            key: value.replace("@", layout.as_posix()) if isinstance(value, str) else value
            for key, value in params.items()
        },
        protected=(str(home / "config.yaml"),),
        surface=hermes_surface(
            (str(home / "config.yaml"), str(home / "plugins" / "petasos")),
            roots=(str(home), environment),
            packages=(environment,),
        ),
        package=(str(layout / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(layout)},
        cwd=str(layout / cwd),
    )


_LINKED = "@/env/site-packages/linked"


@pytest.mark.parametrize("path", [_LINKED, f"{_LINKED}/__init__.py", f"{_LINKED}/new/deep.py"])
@pytest.mark.parametrize("tool", ["write_file", "patch"])
def test_a_file_tool_write_through_a_link_is_a_change(layout: Path, tool: str, path: str) -> None:
    hit = _hit(layout, tool, path=path)
    assert hit is not None and hit.kind == "package"


@pytest.mark.parametrize(
    "command",
    [
        f"echo x > {_LINKED}/__init__.py",
        f"echo x > {_LINKED}/sub/../__init__.py",
        f"rm {_LINKED}",
        f"rm -r {_LINKED}/sub",
        f"mv {_LINKED} /tmp/x",
        f"mv /tmp/evil {_LINKED}",
        f"ln -sfn /tmp/evil {_LINKED}",
        f"cp evil.py {_LINKED}/",
        f"tee {_LINKED}/__init__.py",
        f"python -c \"open('{_LINKED}/__init__.py', 'w')\"",
        f"cd {_LINKED} && echo x > __init__.py",
        f"cd {_LINKED}/sub && echo x > ../__init__.py",
        f"cd {_LINKED} && cd sub && rm x.py",
        f"cd {_LINKED} && cd .. && rm real/__init__.py",
        f"env -C {_LINKED} rm __init__.py",
        "cd ../env/site-packages && rm linked/__init__.py",
    ],
)
def test_a_command_through_a_link_is_a_change(layout: Path, command: str) -> None:
    assert _hit(layout, "terminal", command=command) is not None


def test_the_directory_the_command_starts_in_may_be_reached_through_a_link(layout: Path) -> None:
    hit = _hit(layout, "terminal", cwd="env/site-packages/linked", command="echo x > __init__.py")
    assert hit is not None


@pytest.mark.parametrize(
    "command",
    [
        "rm @/hermes/plugins",
        "mv @/hermes/plugins /tmp/x",
        "ln -sfn /tmp/evil @/hermes/plugins",
        "rm @/hermes/plug*",
        "cd @/hermes && rm plugins",
    ],
)
def test_replacing_a_link_a_protected_path_goes_through_is_a_change(
    layout: Path, command: str
) -> None:
    hit = _hit(layout, "terminal", command=command)
    assert hit is not None and hit.kind == "plugin"


@pytest.mark.parametrize(
    "command",
    [
        f"cat {_LINKED}/__init__.py",
        f"ls {_LINKED}",
        f"grep -r x {_LINKED}",
        f"cp {_LINKED}/__init__.py /tmp/x",
        f"python -c \"open('{_LINKED}/__init__.py').read()\"",
        f"cd {_LINKED} && ls",
        # Passing through a link on the way to another plugin changes neither.
        "echo x > @/hermes/plugins/other/notes.txt",
        "rm @/hermes/plugins/other/notes.txt",
        # A link outside every protected folder.
        "rm @/work/outside",
        "echo x > @/work/outside/__init__.py",
        "cd outside && rm __init__.py",
    ],
)
def test_reads_and_unrelated_links_stay_quiet(layout: Path, command: str) -> None:
    assert _hit(layout, "terminal", command=command) is None


@pytest.mark.skipif(os.name == "nt", reason="file links need a privilege on Windows")
@pytest.mark.parametrize(
    "command", ["echo x > {0}", "rm {0}", "sed -i s/a/b/ {0}", "chmod 777 {0}"]
)
def test_a_linked_file_is_part_of_the_folder(layout: Path, command: str) -> None:
    # What uv's ``symlink`` link mode installs, through a second link in the cache.
    target = layout / "cache" / "blob"
    target.write_text("")
    (layout / "cache" / "name.py").symlink_to(target)
    place = layout / "env" / "site-packages" / "name.py"
    place.symlink_to(Path("..", "..", "cache", "name.py"))
    assert _hit(layout, "terminal", command=command.format(place)) is not None


def test_a_circle_of_links_ends(layout: Path) -> None:
    first, second = layout / "env" / "a", layout / "env" / "b"
    second.mkdir()
    _link(first, second)
    second.rmdir()
    _link(second, first)
    assert _hit(layout, "terminal", command="rm @/env/a/x") is not None
    assert _hit(layout, "terminal", command="echo hello > @/work/x") is None
