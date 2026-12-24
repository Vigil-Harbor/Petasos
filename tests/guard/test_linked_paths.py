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
    _link(tmp_path / "env" / "near", cache)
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
        # A step back up can bring the text to where the link leads.
        "echo x > @/env/near/../../cache/linked/sub/m.py",
        "echo x > @/env/near/../linked/sub/m.py",
        "cd @/env/near/../linked/sub && rm m.py",
        "env -C @/env/near/../linked/sub rm m.py",
        f"find {_LINKED} -name '*.py' -delete",
        f"find {_LINKED} -name '*.py' -exec rm {{}} +",
        f"find {_LINKED} -name '*.py' -exec grep x {{}} \\; -exec rm {{}} \\;",
        f"find {_LINKED} -name '*.py' -exec grep x {{}} \\; -delete",
        f"find {_LINKED} -name '*.json' -exec jq + -i . {{}} \\;",
        f"find . -fprint {_LINKED}/list",
        f"xargs rm {_LINKED}",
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
        "ln -sfT /tmp/evil @/hermes/plugins",
        "ln -s --no-dereference -f /tmp/evil @/hermes/plugins",
        "mv -T ./notes @/hermes/plugins",
        "cp -rT ./notes @/hermes/plugins",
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
        "mv @/hermes/plugins/petas* ./backup",
        "rm -rf @/hermes/plugins/*",
        "rm -rf @/hermes/plugins/pet?sos/__init__.py",
        "rm -rf @/hermes/plug*/petasos",
        "rm -rf @/herm*/plug*/petas*",
        "cd @/hermes/plugins && rm -rf petas*",
        "cd @/hermes/plugins && rm -rf ./*",
        "rm -rf @/store/petas*",
        "rm -rf @/store",
        "cp -r . @/hermes/plugins/",
    ],
)
def test_the_folder_a_link_leads_to_holds_what_it_holds(layout: Path, command: str) -> None:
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
        "rm -rf @/hermes/plugins/oth*",
        "rm -rf @/store/other",
        # Putting another plugin into a linked folder leaves the link alone.
        "cp -r ./notes @/hermes/plugins/",
        "cp -r ./notes @/hermes/plugins",
        "cp -rt @/hermes/plugins ./notes",
        "mv ./notes @/hermes/plugins",
        "rsync -a ./notes @/hermes/plugins/",
        "ln -s @/work/notes @/hermes/plugins",
        # ``find`` that only reads what it finds.
        f"find {_LINKED} -name '*.py' -exec grep -l TODO {{}} +",
        f"find {_LINKED} -name '*.py' -exec grep -l TODO {{}} \\;",
        "find @/hermes/plugins -type f -exec sha256sum {} + -fprint ./list",
        "find @/hermes/plug* -type f -exec grep x {} +",
        # A link outside every protected folder.
        "rm @/work/outside",
        "echo x > @/work/outside/__init__.py",
        "cd outside && rm __init__.py",
    ],
)
def test_reads_and_unrelated_links_stay_quiet(layout: Path, command: str) -> None:
    assert _hit(layout, "terminal", command=command) is None


@pytest.mark.parametrize(
    "command",
    [
        "pip --python {0} list",
        "pip --python={0} list",
        "python -m pip --python {0} list",
        "python -m pip --python={0} list",
        "uv pip list -p {0}",
        "mypy --python-executable {0} src",
        "xargs -n 1 {0} script.py",
        "strace -f {0} script.py",
    ],
)
def test_naming_a_linked_interpreter_to_run_it_stays_quiet(layout: Path, command: str) -> None:
    place = layout / "env" / "bin" / "python"
    place.parent.mkdir()
    _link(place, layout / "cache")
    assert _hit(layout, "terminal", command=command.format(place.as_posix())) is None
    for written in ("rm {0}", "tee {0}", "xargs rm {0}"):
        assert _hit(layout, "terminal", command=written.format(place.as_posix())) is not None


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
