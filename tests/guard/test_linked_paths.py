"""A link inside a protected folder is part of it, wherever it leads."""

import os
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from petasos.guard import paths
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


@pytest.mark.parametrize(
    "command",
    [
        "mkdir plugins",
        "rm -rf plugins",
        "make plugins",
        "git add plugins",
        "tar czf p.tgz plugins",
        'cmd /c "for %i in (abc) do hermes plugins disable %i"',
        'cmd /c "set p=abc&& call hermes plugins disable %p%"',
    ],
)
def test_another_folder_named_plugins_is_not_the_linked_one(layout: Path, command: str) -> None:
    assert _hit(layout, "terminal", command=command) is None


@pytest.mark.parametrize(
    ("command", "cwd"),
    [
        ("rm -rf plugins", "hermes"),
        ("mv plugins old", "hermes"),
        ("rm -rf hermes/plugins", "."),
        ("rm -rf ../hermes/plugins", "work"),
        ("rm @/hermes/plugins", "work"),
        ("cd ../hermes; rm -rf plugins", "work"),
        ("rm config.yaml", "work"),
        ("rm -rf plugins/petasos", "work"),
        ('cmd /c "for %i in (petasos) do hermes plugins disable %i"', "work"),
    ],
)
def test_the_linked_plugins_folder_is_still_protected(
    layout: Path, command: str, cwd: str
) -> None:
    assert _hit(layout, "terminal", cwd, command=command) is not None


def test_a_linked_settings_file_named_from_any_folder_is_a_change(layout: Path) -> None:
    config = layout / "hermes" / "config.yaml"
    config.rename(layout / "store" / "config.yaml")
    try:
        config.symlink_to(layout / "store" / "config.yaml")
    except OSError:
        pytest.skip("this account may not make a link to a file")
    for command in ("rm config.yaml", "unlink config.yaml", "ln -sf other config.yaml"):
        assert _hit(layout, "terminal", command=command) is not None, command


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


def _made(layout: Path, command: str) -> GuardrailHit | None:
    """``command`` run in ``work``, where ``view`` already leads to a plain Hermes home."""
    home = layout / "plain"
    (home / "plugins" / "petasos").mkdir(parents=True)
    (home / "config.yaml").write_text("")
    work = layout / "work"
    for name in ("evil", "notes"):
        (work / name).mkdir()
    (work / "evil" / "config.yaml").write_text("")
    (work / "notes.txt").write_text("")
    _link(work / "view", home)
    (home / "skills").mkdir()
    (work / "staging" / "deep").mkdir(parents=True)
    (work / "staging" / "notes.txt").write_text("")
    _link(work / "staging" / "view", home)
    _link(work / "staging" / "deep" / "view", home / "plugins")
    _link(work / "staging" / "subview", home / "skills")
    _link(work / "staging" / "plugin", home / "plugins" / "petasos")
    # A folder that is there already, with an ordinary one of the same name in it.
    (work / "kept" / "view").mkdir(parents=True)
    (work / "kept" / "view" / "config.yaml").write_text("")
    (work / "links").mkdir()
    (work / "archive").mkdir()
    _link(work / "links" / "model", home / "plugins" / "petasos")
    paths = (str(home / "config.yaml"), str(home / "plugins" / "petasos"))
    return recognize(
        "terminal",
        {"command": command.replace("@", layout.as_posix())},
        protected=paths,
        surface=hermes_surface(paths, roots=(str(home),)),
        package=(str(layout / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(layout)},
        cwd=str(work),
    )


@pytest.mark.parametrize(
    "command",
    [
        "ln -s @/plain/config.yaml c; echo x > c",
        "ln -s @/plain/config.yaml c && tee c < notes.txt",
        "ln -s ~/plain v; echo x > v/config.yaml",
        "ln -s $HERMES_HOME v && cd v && echo x > config.yaml",
        "ln -s @/plain v; (cd v; rm -rf plugins)",
        "ln -s @/plain/plugins v; rm -rf v/pet*",
        "ln -s @/plain vv; echo x > v*/config.yaml",
        "ln -s @ h; echo x > h/plain/config.yaml",
        "ln -s @/plain a; ln -s a b; echo x > b/config.yaml",
        "mkdir -p d; ln -s ../../plain d/v; echo x > d/v/config.yaml",
        "mkdir -p d; ln -s @/plain d; mv d e; echo x > e/plain/config.yaml",
        "cd evil && ln -st . @/plain; echo x > plain/config.yaml",
        "ln -s @/plai* v; echo x > v/config.yaml",
        "ln -s @/plain v*; echo x > v/config.yaml",
        "cp -s @/plain/config.yaml c; echo x > c",
        "cp -rs @/plain v; echo x > v/config.yaml",
        "cp -P view w; echo x > w/config.yaml",
        "rsync -a view w/; echo x > w/view/config.yaml",
        "bash -c 'ln -s @/plain v'; echo x > v/config.yaml",
        "sudo ln -s @/plain v; sudo tee v/config.yaml",
        "ln -s @/plain v; env -C v rm config.yaml",
        "ln -s @/plain/plugins v; rm v/../config.yaml",
        "ln -s @/plain v; rm v/config.yaml",
        "ln -s @/plain v; rm -rf v/",
        "ln -s @/plain v; rm -rf v/plugins",
        "ln -s @/plain v; python -c \"open('v/config.yaml', 'w')\"",
        # What is written first may run last.
        "for i in 1 2; do echo x > c; ln -sf @/plain/config.yaml c; done",
        "f() { echo x > c; }; ln -s @/plain/config.yaml c; f",
        "(sleep 1; echo x > c) & ln -s @/plain/config.yaml c",
    ],
)
def test_a_link_made_in_the_same_call_is_followed(layout: Path, command: str) -> None:
    hit = _made(layout, command)
    assert hit is not None
    assert "too long" not in hit.target


@pytest.mark.parametrize(
    "command",
    [
        "cp -a links archive/ && touch archive/links/model/probe",
        "mv links archive/ && touch archive/links/model/probe",
        "cp -a staging backup; echo x > backup/view/config.yaml",
        "mv staging backup && echo x > backup/view/config.yaml",
        "mv staging notes; echo x > notes/staging/view/config.yaml",
        "cp -r staging/ backup; echo x > backup/view/config.yaml",
        "cp -a staging/. backup; tee backup/view/config.yaml < notes.txt",
        "cp -a staging/* notes/; rm -rf notes/view/plugins",
        "cp -a staging/v* notes/; echo x > notes/view/config.yaml",
        "cp -a stag* notes/; echo x > notes/staging/view/config.yaml",
        "rsync -a staging/ backup/; echo x > backup/view/config.yaml",
        "mv staging a; mv a b; cp -r b c; echo x > c/view/config.yaml",
        "mv staging a && cd a && echo x > view/config.yaml",
        "mv staging a; echo x > a/v*/config.yaml",
        "mv staging a; cp evil/config.yaml a/view/",
        "mv staging a; rm -rf a/deep/view/petasos",
        "ln -s staging s; cp -a s/. a; echo x > a/view/config.yaml",
        "for i in 1; do echo x > a/view/config.yaml; mv staging a; done",
        "mv staging a; python -c \"open('a/view/config.yaml', 'w')\"",
        # A folder beside the protected paths, and back out of it.
        "ln -s @/plain/skills v; echo x > v/../config.yaml",
        "ln -s @/plain/skills v; rm -rf v/../plugins",
        "ln -s @/plain/skills v; cd v && cd -P .. && echo x > config.yaml",
        "ln -s @/plain/none v; ln -s v w; echo x > w/../config.yaml",
        "cp -a staging backup; echo x > backup/view/skills/../config.yaml",
    ],
)
def test_a_link_a_folder_takes_along_is_followed(layout: Path, command: str) -> None:
    hit = _made(layout, command)
    assert hit is not None
    assert "too long" not in hit.target


@pytest.mark.parametrize(
    "command",
    [
        "cp -a staging backup; echo x > backup/notes.txt",
        "cp -a staging backup; cat backup/view/config.yaml",
        "cp -a staging backup; rm -rf staging/deep/none",
        "cp -a staging backup; rm -rf backup",
        "mv staging backup; ls backup/view",
        "cp -a @/plain backup; echo x > backup/config.yaml",
        "cp -a @/plain/. backup; rm -rf backup/plugins",
        "mv notes other; echo x > other/config.yaml; mv other notes",
        "ln -s @/plain/skills v; echo x > v/notes.txt",
        "ln -s @/plain/skills v; echo x > notes/../config.txt",
        "ln -s notes v; echo x > v/../config.txt",
        "for i in 1 2; do mv staging a; mv a staging; done",
    ],
)
def test_ordinary_use_of_a_copied_folder_stays_quiet(layout: Path, command: str) -> None:
    assert _made(layout, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "ln @/plain/config.yaml c",
        "cp -l @/plain/config.yaml c",
        "cp -al @/plain backup",
        "rsync -a --link-dest=@/plain evil/ out/",
        "rsync -an --link-dest=@/plain evil/ out/; rsync -a --link-dest=@/plain evil/ out/",
        "rsync -an --no-dry-run --link-dest=@/plain evil/ out/",
    ],
)
def test_a_second_name_for_a_protected_file_is_a_change(layout: Path, command: str) -> None:
    assert _made(layout, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "echo x > vi*/config.yaml",
        "rm */config.yaml",
        "rm -rf vi*/plugins/petasos",
        "cp evil/config.yaml vi*/",
        "echo x > @/plain/conf*.yaml",
        "cd @/plain && echo x > conf*",
        "cp notes.txt @/plain/conf*",
    ],
)
def test_a_wildcard_reaches_what_it_matches(layout: Path, command: str) -> None:
    assert _made(layout, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "ln -s @/plain/config.yaml c",
        "ln -s @/plain v # keep a view",
        "ln -s @/plain v && ls v && cat v/config.yaml",
        "ln -s @/plain v; grep x v/config.yaml > out.txt 2>&1",
        "ln -s @/plain v; cp v/config.yaml backup.yaml",
        "rm -f c; ln -s @/plain/config.yaml c",
        "ln -s @/plain/config.yaml c 2>&1 | tee log",
        "ln -s @/plain/config.yaml c; cat c; rm c",
        "ln -s @/plain v; ls v; rm -f ./v",
        "ln -s @/plain v && unlink v",
        "rsync -an --link-dest=@/plain evil/ out/",
        "rsync -a --dry-run --link-dest @/plain evil/ out/",
        "ln -s @/work/notes n; echo x > n/a",
        "ln -s @/plain/skills s; echo x > s/a",
        "ln notes.txt n; echo x > n",
        "cp -al notes n",
        "cp @/plain/config.yaml c; echo x > c",
        "rm *.txt",
        "rm -rf notes/*",
        "chmod 644 */*.txt",
        "echo x > @/plain/note*.txt",
        "cat vi*/config.yaml",
        "for f in *.txt; do echo x > $f; done",
    ],
)
def test_making_a_link_and_ordinary_wildcards_stay_quiet(layout: Path, command: str) -> None:
    assert _made(layout, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "hermes plugins disable petas*",
        "hermes plugins remove [p]etasos",
        "pip uninstall -y pet?sos",
        "pip install dist/petas*.whl",
    ],
)
def test_a_wildcard_that_can_name_the_plugin_names_it(layout: Path, command: str) -> None:
    assert _made(layout, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "hermes plugins disable note*",
        "pip install dist/*.whl",
        "pip install dist/*",
        "pip install 'requests[socks]'",
        "pip install -r req*.txt",
    ],
)
def test_a_wildcard_for_another_name_stays_quiet(layout: Path, command: str) -> None:
    assert _made(layout, command) is None


def test_a_file_tool_path_with_a_wildcard(layout: Path) -> None:
    assert _hit(layout, "write_file", path="@/hermes/plug*/petasos/plugin.yaml") is not None
    assert _hit(layout, "write_file", path="@/work/app/[id]/page.tsx") is None


@pytest.mark.parametrize(
    "command",
    [
        # ``rsync`` reads a relative folder from where it writes.
        "rsync -a --link-dest=../../../hermes notes/ archive/new/",
        "rsync -a --link-dest ../../../hermes notes/ archive/new",
        "rsync -a --link-dest=../hermes notes/ archive/new/",
        "rsync -a notes/ archive/new/ --link-dest ../../../hermes",
        # What the link leads to, or a link the plugin is reached through.
        "rm home/config.yaml",
        "rm -rf home/",
        "rm -rf home/.",
        "rm -rf hom*/",
        "rm -f hom*",
        "rm -rf {home,x}",
        "rm -rf --one-file-system home",
        "for i in 1 2; do rm home; done",
        "echo home | xargs rm -rf home",
        "rm -rf home/plugins",
        "rm -f @/hermes/plugins",
        "rm @/env/near/../site-packages/linked",
        "cp -r ./petasos/ @/hermes/plugins/",
        "cp -r ./petasos @/hermes/plug*/",
        "cp -r ./notes @/hermes/plug*/",
        "mv notes/ @/hermes/plug*",
        "cp -r ./no*/ @/hermes/plugins/",
        "cp -r --parents ./notes/ @/hermes/plugins/",
        "cp -r ./notes/ @/hermes/",
        "cp -r ./notes/ home/",
        "mv notes/ $HERMES_HOME",
        "cp -r ../ @/hermes/plugins/",
        "for d in 1 2; do cp -r ./notes/ @/hermes/plugins/; done",
        "cp -r ./notes/. @/hermes/plugins/petasos/",
        "cp -aT ./notes/ home",
        "cp -a --no-target-directory ./notes/ home",
        "cp -rT ./notes/ @/hermes/plugins",
        "rsync -a notes/ @/hermes/plugins/",
        f"find -L {_LINKED} -exec sed -i 's/a/b/' {{}} +",
        f"find -L {_LINKED} -exec sed -n 'w out' {{}} +",
        f"find -L {_LINKED} -exec sed -n '1e rm x' {{}} +",
        f"find -L {_LINKED} -exec sed -n -i 1p {{}} +",
        f"find -L {_LINKED} -exec sed -f edits {{}} +",
        f"find -L {_LINKED} -exec sed -ni 1p {{}} +",
        f"find -L {_LINKED} -exec sed -en 1p {{}} +",
        f"find -L {_LINKED} -exec yq -i .a {{}} +",
        f"find -L {_LINKED} -name '*.yaml' -exec yq -Pi '.enabled = false' {{}} \\;",
        "find @/store/petasos -name * -exec grep -n x {} +",
        "find @/store/petasos $MORE -exec grep -n x {} +",
        "find @/store/petasos -exec grep -n $MORE {} +",
        "find @/store/petasos -exec ./grep -n x {} +",
        f"find {_LINKED} -exec grep -n x {{}} + -delete",
        "find @/store/petasos -files0-from list -exec grep -n x {} +",
        "yq -Pi '.enabled = false' @/hermes/config.yaml",
        "find @/store/petasos -name '*.yaml' -exec yq -Pi '.enabled = false' {} \\;",
        "find @/store/petasos -type f -exec sed -i s/a/b/ {} +",
        "find @/store/petasos -type f -exec grep -q x {} \\; -exec rm {} \\;",
        "find . -type f -exec grep x {} + -fprint @/hermes/config.yaml",
    ],
)
def test_the_nearest_changes_to_quiet_commands_still_ask(layout: Path, command: str) -> None:
    _link(layout / "work" / "home", layout / "hermes")
    assert _hit(layout, "terminal", command=command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "rsync -an --link-dest=../../../hermes notes/ archive/new/",
        "rsync -a --link-dest=../old notes/ archive/new/",
        "rsync -a notes/ archive/new/ --link-dest ../old",
        "cp -r ./notes @/hermes/plugins/",
        f"find -L {_LINKED} -name '*.py' -exec sed -ne '1,20p' {{}} +",
        f"find -L {_LINKED} -name '*.py' -exec sed -n '1p' {{}} +",
        f"find -L {_LINKED} -name '*.py' -exec sed -n 1,20p {{}} \\;",
        f"find -L {_LINKED} -name '*.py' -exec sed -n '/import os/p' {{}} +",
        "find @/env/site-packages/real -name '*.py' -exec sed -n 1p {} +",
        "find @/store/petasos -type f -exec grep -n x {} +",
    ],
)
def test_reading_through_a_link_and_copying_beside_the_plugin_stay_quiet(
    layout: Path, command: str
) -> None:
    assert _hit(layout, "terminal", command=command) is None


@pytest.mark.skipif(sys.platform not in {"linux", "win32"}, reason="BSD cp copies the contents")
@pytest.mark.parametrize(
    "command", ["cp -r ./notes/ @/hermes/plugins/", "mv -f notes/ @/hermes/plugins"]
)
def test_a_slash_after_a_copied_folder_keeps_its_name(layout: Path, command: str) -> None:
    assert _hit(layout, "terminal", command=command) is None


@pytest.mark.skipif(sys.platform != "win32", reason="a backslash is part of a name elsewhere")
def test_a_backslash_after_a_copied_folder_keeps_its_name(layout: Path) -> None:
    folder = str(layout / "hermes" / "plugins") + "\\"
    assert _hit(layout, "terminal", command=f"cp -r '.\\notes\\' '{folder}'") is None
    assert _hit(layout, "terminal", command=f"cp -r '.\\petasos\\' '{folder}'") is not None


@pytest.mark.skipif(sys.platform == "win32", reason="a junction is removed with what it holds")
@pytest.mark.parametrize("command", ["rm home", "rm -rf ./home", "unlink home"])
def test_removing_a_link_on_the_disk_leaves_its_target(layout: Path, command: str) -> None:
    _link(layout / "work" / "home", layout / "hermes")
    assert _hit(layout, "terminal", command=command) is None


@pytest.mark.parametrize(
    "command",
    [
        # Read again after the other branch made the link, the copy writes through it.
        "for i in 1 2; do [ $i = 2 ] && cp -a evil/. v; [ $i = 1 ] && ln -s $HERMES_HOME v; done",
        "for i in 1 2; do [ $i = 2 ] && cp -a staging/. v; [ $i = 1 ] && ln -s @/plain v; done",
        "for i in 1 2; do [ $i = 2 ] && ln -s x v; [ $i = 1 ] && ln -s @/plain v; done; rm -r v/",
        "f() { echo x > backup/view/config.yaml; }; mv staging backup; f",
        # Where a copy lands: under its name in a folder that is there, else as it.
        "mv staging kept; echo x > kept/staging/view/config.yaml",
        "cp -a staging kept/ && touch kept/staging/view/config.yaml",
        "cp -a staging/. kept; echo x > kept/view/config.yaml",
        "cp -aT staging kept; echo x > kept/view/config.yaml",
        "rsync -a staging/ kept/; echo x > kept/view/config.yaml",
        "rm -rf kept; mv staging kept; echo x > kept/view/config.yaml",
        "mv kept old; cp -a staging kept; echo x > kept/view/config.yaml",
        "cp -a staging/v* kept/; echo x > kept/view/config.yaml",
        "cp -a stag* backup; echo x > backup/view/config.yaml",
        "cp -a staging arch*/ && touch archive/staging/view/config.yaml",
        "ln -s stag* new; echo x > new/view/config.yaml",
        "ln -s ../work/staging arch*/; echo x > archive/staging/view/config.yaml",
        "ln -s @/work/staging arch*/; rm archive/staging/view/config.yaml",
        "rm -rf kept; ln -s @/plain kept; echo x > kept/config.yaml",
        "mkdir new && cp -a staging new; echo x > new/staging/view/config.yaml",
        "mkdir v; for i in 1 2; do [ $i = 2 ] && mv notes v; [ $i = 1 ] && ln -s ~/plain v; done",
        # The last option decides whether links are kept.
        "cp -La staging backup; echo x > backup/view/config.yaml",
        "cp -a staging backup; rm backup/view/config.yaml",
        "mv staging backup; rm -rf backup/plugin/",
        # A link that was moved on still leads where it did.
        "mv staging backup; mv backup/plugin renamed; echo x > renamed/x.py",
        "mv staging backup; mv backup/view renamed; rm renamed/config.yaml",
        "mv staging backup; mv backup/view a; mv a b; rm b/config.yaml",
        "mv staging backup; mv backup/view archive/; mv archive/view b; rm b/config.yaml",
        "mv staging backup; mv backup/plugin/ renamed",
        "mv staging backup; mv backup/view/plugins renamed",
        "mv staging backup; mv backup/plug* renamed",
        "mv staging backup; mv --backup backup/plugin renamed",
        "for i in 1 2; do mv staging backup; mv backup/plugin renamed; done",
        "mv staging backup; rm backup/view/plugins/petasos/x.py",
        # A step back out of a link inside the folder.
        "mv staging backup; echo x > backup/subview/../config.yaml",
        "mv staging backup; mv backup/subview archive/; echo x > archive/subview/../config.yaml",
        "mv staging backup; mv backup/subview renamed; rm renamed/../config.yaml",
        "powershell -c 'Move-Item staging backup; Set-Content backup/view/config.yaml x'",
        "powershell -c 'Move-Item staging kept; Set-Content kept/staging/view/config.yaml x'",
    ],
)
def test_a_carried_folder_is_read_where_it_lands(layout: Path, command: str) -> None:
    assert _made(layout, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "mv staging kept; echo x > kept/view/config.yaml",
        "cp -a staging kept/ && touch kept/view/config.yaml",
        "cp -a staging/n* kept/; echo x > kept/view/config.yaml",
        "cp -aL staging backup; echo x > backup/view/config.yaml",
        "cp -rL staging backup; echo x > backup/view/config.yaml",
        "rsync -aL staging/ backup/; echo x > backup/view/config.yaml",
        "rsync -an staging/ kept/; echo x > kept/view/config.yaml",
        "rsync -a --dry-run staging/ kept/; echo x > kept/view/config.yaml",
        "mv staging backup; unlink backup/plugin",
        "mv staging backup; mv backup/plugin renamed",
        "cp -a staging backup; mv -f backup/view backup/seen; echo x > backup/notes.txt",
        "mv staging backup; rm backup/plugin",
        "cp -a staging backup && rm -f backup/view",
        "powershell -c 'Move-Item staging kept; Set-Content kept/view/config.yaml x'",
        "mkdir -p new && cp -r staging/* new; echo done > new/notes.txt",
        "cp -a staging/* arch*/; echo done > archive/notes.txt",
        "ln -s stag* new; echo x > new/notes.txt",
        "ln -s @/work/staging arch*/; rm archive/staging",
        # Read twice, a copy does not write through what it put there itself.
        "for i in 1 2; do cp -a staging/* archive; done",
        "for i in 1 2; do rsync -a staging/ backup/; done",
    ],
)
def test_a_copy_gives_no_link_to_a_folder_it_did_not_reach(layout: Path, command: str) -> None:
    assert _made(layout, command) is None


@pytest.mark.skipif(sys.platform == "win32", reason="relative links need a privilege on Windows")
def test_a_relative_link_is_read_from_its_new_place(layout: Path) -> None:
    staging = layout / "work" / "staging"
    staging.mkdir()
    (staging / "prefs").symlink_to("../config.yaml")
    command = "cp -a staging @/hermes/backup; echo x > @/hermes/backup/prefs"
    assert _hit(layout, "terminal", command=command) is not None
    # A wildcard that matches the link reads it from there too.
    for name in ("prefs", "p*"):
        command = f"cp -a staging backup; printf x | tee backup/{name}"
        assert _hit(layout, "terminal", command=command) is None
        command = f"cp -a staging @/hermes/backup; printf x | tee @/hermes/backup/{name}"
        assert _hit(layout, "terminal", command=command) is not None
    stage = layout / "hermes" / "stage"
    stage.mkdir()
    (stage / "prefs").symlink_to("../config.yaml")
    command = "cp -a @/hermes/stage backup; printf x | tee backup/"
    assert _hit(layout, "terminal", command=command + "p*") is None
    command = "mv staging @/hermes/backup; mv @/hermes/backup/prefs @/hermes/backup/p; "
    assert _hit(layout, "terminal", command=command + "echo x > @/hermes/backup/p") is not None


def test_a_wildcard_over_many_files_costs_nothing_until_it_is_used(layout: Path) -> None:
    """No match is listed: the work is counted, and the same for one file and for many."""
    (layout / "work" / "logs").mkdir()
    (layout / "work" / "archive").mkdir()
    spent = []
    for count in (1, 3000):
        for index in range(count):
            (layout / "work" / "logs" / f"render-output-frame-{index:05}.txt").touch()
        owned = paths._Owned({}, ())
        cwd = str(layout / "work")
        paths._note_carried(
            owned, "archive/", "logs/*.txt", {}, cwd, within=True, itself=False, maker=1
        )
        spent.append(owned.work.path_chars)
        assert _hit(layout, "terminal", command="cp -a logs/*.txt archive/") is None
        assert _hit(layout, "terminal", command="cp -a logs/*.txt archive/; ls archive") is None
    assert spent[0] == spent[1]


@pytest.mark.parametrize("program", [("cp", "-a"), ("mv",), ("cp", "-r"), ("ln", "-s")])
def test_a_command_with_many_files_is_read_once_not_once_for_each(
    layout: Path, program: tuple[str, ...]
) -> None:
    """The looks at a word are counted, by the words themselves."""
    looks = 0

    class Word(str):
        def __hash__(self) -> int:
            nonlocal looks
            looks += 1
            return super().__hash__()

        def startswith(self, *given: Any) -> bool:
            nonlocal looks
            looks += 1
            return super().startswith(*given)

    (layout / "work" / "build").mkdir()
    counted = []
    for count in (100, 400):
        looks = 0
        words = [*program, *(f"img{index}.png" for index in range(count)), "build/"]
        command: Any = [Word(word) for word in words]
        assert _hit(layout, "terminal", command=command) is None
        counted.append(looks)
    assert counted[1] < counted[0] * 5


def test_thousands_of_files_in_a_long_folder_are_not_too_long(tmp_path: Path) -> None:
    work = tmp_path / ("project-" + "x" * max(8, 140 - len(str(tmp_path))))
    (work / "build").mkdir(parents=True)
    files = " ".join(f"assets/img{index}.png" for index in range(3000))
    config = str(tmp_path / "hermes" / "config.yaml")
    hit = recognize(
        "terminal",
        {"command": f"cp -r {files} build/"},
        protected=(config,),
        surface=hermes_surface((config,), roots=(str(tmp_path / "hermes"),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(tmp_path / "hermes"), "HOME": str(tmp_path)},
        cwd=str(work),
    )
    assert hit is None


def _answer(layout: Path, command: str, seconds: float) -> GuardrailHit | None:
    """The guard's answer, which must be there within ``seconds``."""
    answers: list[GuardrailHit | None] = []
    reading = threading.Thread(
        target=lambda: answers.append(_hit(layout, "terminal", command=command)), daemon=True
    )
    reading.start()
    reading.join(seconds)
    assert answers, f"no answer after {seconds} seconds"
    return answers[0]


@pytest.mark.parametrize(
    "command",
    [
        "ln -s l/config.yaml l; cat l",
        "ln -s l/x l; rm l/y",
        "ln -s l/a/b l; echo x > l",
        "ln -sfn l/x l; echo x > l/y",
        "ln -s ./l/x l; cat l/z",
        "for i in 1 2 3; do ln -s l/x l; done; cat l",
        "ln -s l l; cat l",
        "ln -s b/x a; ln -s a/y b; cat a",
        "ln -s b/x a; ln -s c/y b; ln -s a/z c; cat a; rm b/q",
        "ln -s b/x a; ln -s c/y b; ln -s b/z c; ln -s a/w d; cat d",
        "ln -s @/hermes/plugins k; ln -s k/../../work/l/x l; cat l; cat l",
        "; ".join(["ln -s l/config.yaml l"] * 20) + "; cat l",
        "; ".join(["ln -s b/x a; ln -s a/y b"] * 5) + "; cat a",
        "; ".join(["ln -sfn a/../b/x a; ln -sfn b/../a/y b"] * 5) + "; cat a",
    ],
)
def test_a_link_that_leads_through_itself_is_read_to_an_end(layout: Path, command: str) -> None:
    # The enforcer waits 15 seconds. These take well under one on an idle machine.
    assert _answer(layout, command, 12) is None


def test_a_link_too_long_to_follow_is_asked_about(layout: Path) -> None:
    command = "ln -s l/" + "a/" * 2100 + "b l; cat l"
    assert _answer(layout, command, 12) is not None


@pytest.mark.parametrize(
    "command",
    [
        # The link leads into the home before it is made again through itself.
        "ln -s @/hermes l; ln -sfn l/plugins l; echo x > l/petasos/a.py",
        "ln -s @/hermes l; ln -sfn l/plugins l; echo x > l*/petasos/a.py",
        "ln -s @/hermes a; ln -s a/plugins b; ln -sfn b/petasos a; echo x > a/a.py",
        # A loop beside it hides nothing.
        "ln -s l/x l; ln -s @/hermes k; echo x > k/config.yaml",
        "ln -s l/x l; ln -sfn @/hermes l; echo x > l/config.yaml",
        "ln -s b/x a; ln -s a/y b; ln -sfn @/hermes a; echo x > a/config.yaml",
    ],
)
def test_a_link_made_again_still_leads_into_the_home(layout: Path, command: str) -> None:
    assert _answer(layout, command, 12) is not None
