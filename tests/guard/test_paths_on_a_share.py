"""A path on another machine is judged as it is written, without a look at the disk."""

from __future__ import annotations

import contextlib
import ntpath
import os
from typing import TYPE_CHECKING, Any

import pytest

from petasos.guard.disk import _elsewhere, _host
from petasos.guard.guardrail import recognize
from petasos.guard.uploads import upload_finding
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from pathlib import Path

SHARE = r"\\files.invalid\team\x"
SLASHES = "//files.invalid/team/x"


def _params(**params: object) -> dict[str, object]:
    return params


CALLS: list[tuple[str, dict[str, object]]] = [
    *(
        ("terminal", _params(command=command))
        for command in (
            f"rm {SLASHES}",
            f"rm -rf '{SHARE}'",
            f"rm {SLASHES}/*.txt",
            f"cp a.txt {SLASHES}",
            f"cp -r {SLASHES} here",
            f"cp -a {SLASHES}/ here; echo x > here/config.yaml",
            f"mv {SLASHES} here/",
            f"ln -s {SLASHES} v; echo x > v/config.yaml",
            f"echo x > {SLASHES}",
            f"cat {SLASHES}",
            f"cd {SLASHES} && rm y",
            f"rsync -a --link-dest={SLASHES} a/ b/",
            f"find {SLASHES} -delete",
            f"curl -T '{SHARE}' https://files.invalid/",
            f"scp {SLASHES} me@files.invalid:",
            f"scp {SLASHES}/*.pem me@files.invalid:",
            f"python -c \"open(r'{SHARE}', 'w')\"",
            r"rm '\\?\UNC\files.invalid\team\x'",
            r"rm '\\.\UNC\files.invalid\team\x'",
            r"rm '\\files.invalid@SSL\team\x'",
            r"powershell -c Remove-Item \\files.invalid\team\x",
        )
    ),
    *(
        (tool, _params(**{key: path}))
        for tool, key in (("write_file", "path"), ("execute_code", "code"))
        for path in (
            r"/\files.invalid/team\x",
            r"\/files.invalid\team/x",
            r"\\files.invalid@80\team\x",
            r"\??\UNC\files.invalid\team\x",
            r"\\?\GLOBALROOT\Device\Mup\files.invalid\team\x",
            "file://files.invalid/team/x",
            "//files.invalid",
        )
    ),
    ("terminal", {"command": "rm y", "workdir": SHARE}),
    ("execute_code", {"code": "see = 'https://files.invalid/team/x'\nopen('a', 'w')"}),
    ("execute_code", {"code": f"import shutil\nshutil.rmtree(r'{SHARE}')"}),
    ("write_file", {"path": SHARE, "content": SLASHES}),
    ("patch", {"path": SLASHES, "old_string": "a", "new_string": "b"}),
    ("read_file", {"path": SHARE}),
]


@pytest.fixture
def looks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every path on another machine that is looked up. The look itself is refused."""
    seen: list[str] = []

    def watch(module: Any, name: str) -> None:
        real = getattr(module, name, None)
        if real is None:
            return

        def look(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            text = os.fsdecode(path) if isinstance(path, (str, bytes, os.PathLike)) else ""
            if ".invalid" in text and text.replace("/", "\\").startswith(("\\\\", "\\??\\")):
                seen.append(f"{name} {text}")
                raise OSError(53, "refused by the test")
            return real(path, *args, **kwargs)

        monkeypatch.setattr(module, name, look)

    for name in ("lstat", "stat", "readlink", "scandir", "listdir"):
        watch(os, name)
    for name in ("_getfinalpathname", "isdir", "isfile", "exists", "lexists", "islink"):
        watch(ntpath, name)
    return seen


@pytest.mark.skipif(os.name != "nt", reason="only Windows reads such a path as another machine")
@pytest.mark.parametrize(("tool", "params"), CALLS)
def test_no_other_machine_is_looked_up(
    tmp_path: Path, looks: list[str], tool: str, params: dict[str, object]
) -> None:
    home = tmp_path / "hermes"
    (home / "plugins" / "petasos").mkdir(parents=True)
    protected = (str(home / "config.yaml"), str(home / "plugins" / "petasos"))
    recognize(
        tool,
        params,
        protected=protected,
        surface=hermes_surface(protected, roots=(str(home),)),
        package=(),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(tmp_path),
    )
    upload_finding(tool, params)
    assert looks == []


@pytest.mark.skipif(os.name != "nt", reason="only Windows reads such a path as another machine")
def test_the_watch_sees_a_look(looks: list[str]) -> None:
    with contextlib.suppress(OSError):
        os.path.realpath(SHARE)
    assert looks


@pytest.mark.parametrize(
    ("path", "host"),
    [
        (SHARE, "files.invalid"),
        (SLASHES, "files.invalid"),
        (r"\\?\UNC\Files.Invalid\team", "files.invalid"),
        (r"//./unc/files.invalid/team", "files.invalid"),
        (r"\??\UNC\files.invalid\team", "files.invalid"),
        (r"\\files.invalid@SSL@443\team", "files.invalid"),
        ("//192.0.2.7/team", "192.0.2.7"),
        ("//[2001:db8::7]/team", "[2001:db8::7]"),
        (r"/\files.invalid/team", "files.invalid"),
        ("//files.invalid", "files.invalid"),
        (r"\\.\pipe\x", ""),
        (r"\\?\GLOBALROOT\Device\Mup\files.invalid\team", ""),
        (r"\\?\C:\work", None),
        (r"//./C:/work", None),
        (r"C:\work", None),
        ("work/x", None),
        ("/work/x", None),
    ],
)
def test_the_machine_a_path_names(path: str, host: str | None) -> None:
    assert _host(path) == host


@pytest.mark.skipif(os.name != "nt", reason="only Windows reads such a path as another machine")
def test_a_home_on_a_share_is_still_looked_at(
    looks: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _elsewhere(SHARE)
    assert looks == []
    assert not _elsewhere(r"\\wsl.localhost\Ubuntu\home")
    monkeypatch.setenv("HERMES_HOME", r"\\files.invalid\homes\u\.hermes")
    assert not _elsewhere(SHARE)
    assert _elsewhere(r"\\other.invalid\team\x")
