"""The published install, run as a person runs it, before the release exists.

A copy of this checkout is given the next version number the way a release
does it, and its wheel is served from ``127.0.0.1``. A ``git`` first on
``PATH`` sends the README's repository address to a local repository, so the
commands under test are the published ones, unchanged. Hermes drops git
settings it inherits, so the environment cannot do that redirection.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

import petasos
from petasos.hermes.invocation import RELEASED_COMMAND, RELEASED_SPEC
from tests.hermes_host.client import fresh_home
from tests.hermes_host.marks import requires_hermes_at_least, requires_hermes_sandbox
from tests.hermes_host.test_environment import (
    _enforcing,
    _hermes,
    _petasos,
    _process,
    _run,
    _serve,
    _serve_wheel,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = requires_hermes_sandbox

_ROOT = Path(__file__).resolve().parents[2]
_REPOSITORY = RELEASED_SPEC.partition("#")[0]


class _Release:
    """The next release: a repository, a wheel, and an index that serves it."""

    def __init__(self, sandbox: Path, root: Path) -> None:
        major, minor, *_ = petasos.__version__.split(".")
        self.version = f"{major}.{int(minor) + 1}.0"
        self.repo = root / "repo"
        shutil.rmtree(root, ignore_errors=True)
        self.repo.mkdir(parents=True)
        for name in ("petasos", "hermes-plugin", "scripts"):
            shutil.copytree(
                _ROOT / name,
                self.repo / name,
                ignore=shutil.ignore_patterns("__pycache__", "node_modules"),
            )
        for name in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copyfile(_ROOT / name, self.repo / name)
        self._git("init", "--quiet")
        self.commit("before the release")
        self.python = str(sandbox / "venv" / "bin" / "python")
        self.dist = root / "dist"
        self._build(self.version)
        wheel = next(self.dist.glob("*.whl"))
        self.index_root = root / "index"
        self.index, self.server = _serve_wheel(self.index_root, "petasos", wheel)
        self.bin = root / "bin"
        self.bin.mkdir()
        shim = self.bin / "git"
        redirect = f"url.file://{self.repo}.insteadOf={_REPOSITORY}"
        git = shutil.which("git")
        shim.write_text(f'#!/bin/sh\nexec {git} -c "{redirect}" "$@"\n', encoding="utf-8")
        shim.chmod(0o755)

    def next(self) -> None:
        """Publish the minor release after this one, beside it on the index."""
        major, minor, *_ = self.version.split(".")
        self.version = f"{major}.{int(minor) + 1}.0"
        self._build(self.version)
        for wheel in self.dist.glob("*.whl"):
            shutil.copy(wheel, self.index_root / "wheels" / wheel.name)
        links = "".join(
            f'<a href="../../wheels/{wheel.name}">{wheel.name}</a>'
            for wheel in sorted(self.dist.glob("*.whl"))
        )
        page = self.index_root / "simple" / "petasos" / "index.html"
        page.write_text(f"<!DOCTYPE html><html><body>{links}</body></html>\n", encoding="utf-8")
        # uv keeps an index page for ten minutes, so the new one gets a new address.
        self.server.terminate()
        self.server.wait(timeout=10)
        self.index, self.server = _serve(self.index_root)
        self.commit(f"release {self.version}")

    def _build(self, version: str) -> None:
        """Give the copy ``version`` the way a release does, and build its wheel."""
        package = self.repo / "petasos" / "__init__.py"
        text, changed = re.subn(
            r'(?m)^__version__ = ".*"$',
            f'__version__ = "{version}"',
            package.read_text(encoding="utf-8"),
        )
        assert changed == 1
        package.write_text(text, encoding="utf-8")
        for script in ("write_plugin_version", "write_sdk_plugin"):
            self._command([self.python, "-m", f"scripts.{script}"])
        self._command(["uv", "build", "--wheel", "--out-dir", str(self.dist), "."])

    def run(
        self, sandbox: Path, home: Path, args: list[str], *, index: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """Run ``args`` with this repository published, and its wheel too when ``index``."""
        # An extra index wins for the names it serves. PyPI has the rest.
        env = {"UV_EXTRA_INDEX_URL": self.index} if index else {}
        first_on_path = ["sh", "-c", 'PATH="$0:$PATH" exec "$@"', str(self.bin)]
        return _run(sandbox, home, [*first_on_path, *args], extra_env=env)

    def assert_source_of(self, home: Path) -> None:
        """Hermes took the plugin from this repository, not from the internet."""
        record = json.loads((home / "plugins" / ".install-metadata.json").read_text("utf-8"))
        assert record["petasos"]["revision"] == self._git("rev-parse", "HEAD").strip()

    def commit(self, message: str) -> None:
        self._git("add", "--all")
        who = ("-c", "user.email=petasos@example.com", "-c", "user.name=Petasos")
        self._git(*who, "commit", "--quiet", "--message", message)

    def _git(self, *args: str) -> str:
        return self._command(["git", *args])

    def _command(self, args: list[str]) -> str:
        done = subprocess.run(args, cwd=self.repo, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
        return done.stdout


@pytest.fixture
def release(petasos_wheel: Path, request: pytest.FixtureRequest) -> Iterator[_Release]:
    built = _Release(petasos_wheel, petasos_wheel / "tmp" / f"release-{request.node.name}")
    try:
        yield built
    finally:
        built.server.terminate()
        built.server.wait(timeout=10)


def _said(done: subprocess.CompletedProcess[str]) -> str:
    return done.stdout[-3000:] + done.stderr[-3000:]


def _assert_protected(sandbox: Path, home: Path, version: str) -> None:
    state = _enforcing(sandbox, home)
    assert state["error"] is None, state
    assert state["version"] == version
    assert isinstance(state["block"], str) and state["block"].strip()
    assert state["clean"] is None


def test_the_readme_command_protects_a_fresh_home(
    petasos_wheel: Path, release: _Release, request: pytest.FixtureRequest
) -> None:
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    line = next(row.strip() for row in readme.splitlines() if "hermes plugins install" in row)
    release.commit("release")
    home = fresh_home(petasos_wheel, request.node.name)
    installed = release.run(petasos_wheel, home, shlex.split(line))
    assert installed.returncode == 0, _said(installed)
    release.assert_source_of(home)
    _assert_protected(petasos_wheel, home, release.version)
    # The person's first look: protected, with nothing left to do.
    doctor = _hermes(petasos_wheel, home, ["petasos", "doctor"])
    assert doctor.returncode == 0, _said(doctor)


def test_the_released_installer_protects_a_fresh_home(
    petasos_wheel: Path, release: _Release, request: pytest.FixtureRequest
) -> None:
    """``petasos hermes install --released`` prints the command, and --run runs it."""
    release.commit("release")
    home = fresh_home(petasos_wheel, request.node.name)
    shown = _petasos(petasos_wheel, home, ["hermes", "install", "--released"])
    assert shown.returncode == 0, _said(shown)
    assert RELEASED_COMMAND in shown.stdout
    assert not (home / "plugins").exists()
    python = str(petasos_wheel / "venv" / "bin" / "python")
    installed = release.run(
        petasos_wheel, home, [python, "-m", "petasos", "hermes", "install", "--released", "--run"]
    )
    assert installed.returncode in (0, 1), _said(installed)
    release.assert_source_of(home)
    _assert_protected(petasos_wheel, home, release.version)


def test_two_profiles_are_protected_and_a_later_release_reaches_both(
    petasos_wheel: Path, release: _Release, request: pytest.FixtureRequest
) -> None:
    """Hermes gives every profile of a home one environment, so one Petasos."""
    release.commit("release")
    home = fresh_home(petasos_wheel, request.node.name)
    coder = home / "profiles" / "coder"
    default = shlex.split(RELEASED_COMMAND)
    second = ["hermes", "-p", "coder", *default[1:]]
    first = release.run(petasos_wheel, home, default)
    assert first.returncode == 0, _said(first)
    created = _hermes(petasos_wheel, home, ["profile", "create", "coder"])
    assert created.returncode == 0, _said(created)
    added = release.run(petasos_wheel, home, second)
    assert added.returncode == 0, _said(added)
    for each in (home, coder):
        _assert_protected(petasos_wheel, each, release.version)

    release.next()
    for command in (default, second):
        moved = release.run(petasos_wheel, home, [*command, "--force"])
        assert moved.returncode == 0, _said(moved)
        # One profile has moved and the other has not: both still check.
        for each in (home, coder):
            _assert_protected(petasos_wheel, each, release.version)


def test_a_plugin_whose_package_is_too_old_says_so_and_the_command_it_names_fixes_it(
    petasos_wheel: Path, release: _Release, request: pytest.FixtureRequest
) -> None:
    """The plugin once asked for 0.5, and the 0.5.0 on PyPI has no Hermes adapter."""
    project = release.repo / "hermes-plugin" / "petasos" / "pyproject.toml"
    ready = project.read_text(encoding="utf-8")
    old, changed = re.subn(r'"petasos>=[^"]*"', '"petasos>=0.5,<0.6"', ready)
    assert changed == 1
    project.write_text(old, encoding="utf-8")
    release.commit("a plugin that accepts a package too old for it")
    home = fresh_home(petasos_wheel, request.node.name)
    installed = release.run(petasos_wheel, home, shlex.split(RELEASED_COMMAND), index=False)
    assert installed.returncode == 0, _said(installed)
    release.assert_source_of(home)
    blocked = _any_call(petasos_wheel, home)
    assert "0.5.0" in blocked and "too old" in blocked
    doctor = _hermes(petasos_wheel, home, ["petasos", "doctor"])
    assert doctor.returncode == 2, _said(doctor)
    fix = re.search(r"Run (hermes .+?) and restart", doctor.stdout)
    assert fix is not None, doctor.stdout

    fix_command = shlex.split(fix.group(1))
    assert "may not be out yet" in doctor.stdout

    # Before a release there is nothing newer to install, and the message says so.
    release.run(petasos_wheel, home, fix_command, index=False)
    assert _any_call(petasos_wheel, home) == blocked

    # The plugin asks for the release first, and PyPI gets it a little later.
    project.write_text(ready, encoding="utf-8")
    release.commit("release")
    early = release.run(petasos_wheel, home, fix_command, index=False)
    assert early.returncode != 0, _said(early)
    assert _any_call(petasos_wheel, home) == blocked

    fixed = release.run(petasos_wheel, home, fix_command)
    assert fixed.returncode == 0, _said(fixed)
    release.assert_source_of(home)
    _assert_protected(petasos_wheel, home, release.version)


def test_the_fix_is_for_the_profile_that_is_broken(
    petasos_wheel: Path, release: _Release, request: pytest.FixtureRequest
) -> None:
    """Hermes runs a command that names no profile for the one last chosen."""
    project = release.repo / "hermes-plugin" / "petasos" / "pyproject.toml"
    ready = project.read_text(encoding="utf-8")
    project.write_text(re.sub(r'"petasos>=[^"]*"', '"petasos>=0.5,<0.6"', ready), encoding="utf-8")
    release.commit("a plugin that accepts a package too old for it")
    home = fresh_home(petasos_wheel, request.node.name)
    installed = release.run(petasos_wheel, home, shlex.split(RELEASED_COMMAND), index=False)
    assert installed.returncode == 0, _said(installed)
    assert _hermes(petasos_wheel, home, ["profile", "create", "coder"]).returncode == 0
    assert _hermes(petasos_wheel, home, ["profile", "use", "coder"]).returncode == 0

    doctor = _hermes(petasos_wheel, home, ["-p", "default", "petasos", "doctor", "--json"])
    assert doctor.returncode == 2, _said(doctor)
    report = json.loads(doctor.stdout)
    assert report["verdict"] == "not_protected" and report["home"] == str(home)

    project.write_text(ready, encoding="utf-8")
    release.commit("release")
    fixed = release.run(petasos_wheel, home, shlex.split(report["checks"][0]["next_step"]))
    assert fixed.returncode == 0, _said(fixed)
    assert not (home / "profiles" / "coder" / "plugins" / "petasos").exists()
    assert _hermes(petasos_wheel, home, ["profile", "use", "default"]).returncode == 0
    _assert_protected(petasos_wheel, home, release.version)


def _any_call(sandbox: Path, home: Path) -> str:
    """What Hermes answers for a harmless call: the block message, or nothing."""
    code = textwrap.dedent(
        """\
        import json
        import hermes_cli.main
        from hermes_cli.plugins import get_plugin_manager, _dispatch_pre_tool_call_hooks
        get_plugin_manager().discover_and_load()
        block, _modified = _dispatch_pre_tool_call_hooks(
            "read_file", {"path": "notes.txt"}, task_id="task-1", session_id="session-1",
            tool_call_id="call-1", turn_id="turn-1", api_request_id="api-1",
            conversation_id="conv-1",
        )
        print(json.dumps({"block": block}))
        """
    )
    answer: dict[str, Any] = _process(sandbox, home, code)
    return str(answer["block"] or "")


def test_the_reinstall_petasos_names_keeps_an_added_scanner(
    petasos_wheel: Path, release: _Release, request: pytest.FixtureRequest
) -> None:
    """``--force`` puts a fresh plugin directory there, which lists no scanner."""
    # A small package stands in for PromptGuard's gigabyte of them.
    project = release.repo / "pyproject.toml"
    text = project.read_text("utf-8")
    start = text.index("prompt-guard = [")
    end = text.index("]", start) + 1
    text = text[:start] + 'prompt-guard = ["humanize>=4,<5"]' + text[end:]
    project.write_text(text, encoding="utf-8")
    release.next()
    home = fresh_home(petasos_wheel, request.node.name)
    installed = release.run(petasos_wheel, home, shlex.split(RELEASED_COMMAND))
    assert installed.returncode == 0, _said(installed)
    listed = home / "plugins" / "petasos" / "pyproject.toml"
    release.run(petasos_wheel, home, ["hermes", "petasos", "scanner", "add", "prompt_guard"])
    assert "petasos[prompt-guard]" in listed.read_text("utf-8")

    named = _process(
        petasos_wheel,
        home,
        "import json, pathlib\n"
        "from petasos.hermes.doctor_support import install_command\n"
        f"print(json.dumps({{'line': install_command(pathlib.Path({str(home)!r}))}}))\n",
    )["line"]
    assert "--force; " in named
    again = release.run(petasos_wheel, home, ["bash", "-c", named])
    assert "petasos[prompt-guard]" in listed.read_text("utf-8"), _said(again)
    _assert_protected(petasos_wheel, home, release.version)


@requires_hermes_at_least((1, 1, 0))
def test_a_home_with_the_sdk_plugin_keeps_it(
    petasos_wheel: Path, release: _Release, request: pytest.FixtureRequest
) -> None:
    """Neither doctor's advice nor either install puts the older entry in its place."""
    release.commit("release")
    home = fresh_home(petasos_wheel, request.node.name)
    from_sdk = RELEASED_COMMAND.replace(RELEASED_SPEC, f"{RELEASED_SPEC}-sdk")
    installed = release.run(petasos_wheel, home, shlex.split(from_sdk))
    assert installed.returncode == 0, _said(installed)
    plugin = home / "plugins" / "petasos"
    ours = [plugin / name for name in ("__init__.py", "plugin.yaml")]
    before = [path.read_bytes() for path in ours]
    assert b"from hermes_sdk import" in before[0]
    _protected_with_nothing_to_do(petasos_wheel, home)

    ours[1].write_bytes(before[1] + b"# edited\n")
    broken = _hermes(petasos_wheel, home, ["petasos", "doctor", "--json"])
    step = next(
        check["next_step"]
        for check in json.loads(broken.stdout)["checks"]
        if check["id"] == "plugin_manifest"
    )
    repaired = release.run(petasos_wheel, home, ["bash", "-c", step])
    assert [path.read_bytes() for path in ours] == before, _said(repaired)
    _protected_with_nothing_to_do(petasos_wheel, home)

    developed = _petasos(petasos_wheel, home, ["hermes", "install", "--home", str(home)])
    assert developed.returncode == 0, _said(developed)
    assert b"from hermes_sdk import" in ours[0].read_bytes()
    assert b">=1.1.0" in ours[1].read_bytes()
    _protected_with_nothing_to_do(petasos_wheel, home)


def _protected_with_nothing_to_do(sandbox: Path, home: Path) -> None:
    state = _enforcing(sandbox, home)
    assert state["error"] is None and state["block"] and state["clean"] is None, state
    doctor = _hermes(sandbox, home, ["petasos", "doctor", "--json"])
    report = json.loads(doctor.stdout)
    assert doctor.returncode == 0 and report["verdict"] == "protected", _said(doctor)
    files = next(check for check in report["checks"] if check["id"] == "plugin_files")
    assert "Hermes 1.1 and later" in files["summary"]
