"""The scanner command names a scanner, and says what happens next."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

import pytest

from petasos.cli import main
from petasos.config.layers import resolve
from petasos.hermes import semgrep_host
from petasos.hermes.dependencies import ChangeBlocked, change_lock
from petasos.hermes.invocation import command
from petasos.hermes.scanners_cmd import change_scanner
from petasos.hermes.wheel import wheel_filename


def _project(home: Path, requirement: str = "petasos==0.4.0") -> Path:
    plugin = home / "plugins" / "petasos"
    plugin.mkdir(parents=True)
    path = plugin / "pyproject.toml"
    path.write_text(
        "[project]\n"
        'name = "petasos-hermes-plugin"\n'
        'version = "0.4.0"\n'
        f'dependencies = ["{requirement}"]\n'
        "\n"
        "[tool.uv.sources]\n"
        'petasos = { path = "wheels/petasos.whl" }\n',
        encoding="utf-8",
    )
    return path


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(argv)
    return code, capsys.readouterr().out


def test_an_unknown_name_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A package specifier is not a scanner name, and the answer lists the names."""
    code, out = _run(["scanner", "add", "petasos[prompt-guard]", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert "no scanner named" in out
    assert "prompt_guard" in out
    assert "presidio" in out
    assert "semgrep" in out


def test_add_names_the_scanner_and_the_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Adding PromptGuard edits the dependency list and says what happens next."""
    project = _project(tmp_path)
    from petasos.scanners.prepare import PrepareResult

    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.profile_secrets", lambda home: {"HF_TOKEN": "synthetic"}
    )
    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.prepare_in_runtime",
        lambda home, spec, **_: PrepareResult("ready", "PromptGuard's model is ready."),
    )
    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.republish",
        lambda: (True, "Hermes rebuilt the environment a new process runs."),
    )
    code, out = _run(["scanner", "add", "prompt_guard", "--home", str(tmp_path)], capsys)
    text = project.read_text(encoding="utf-8")
    assert "petasos[prompt-guard]==0.4.0" in text
    assert 'path = "wheels/petasos.whl"' in text
    assert "PromptGuard" in out
    assert "Restart Hermes" in out
    assert "model is ready" in out
    assert code == 0


def test_add_without_hermes_still_edits_the_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dependency list changes even when this Python cannot ask Hermes to rebuild."""
    project = _project(tmp_path)
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert "petasos[presidio]==0.4.0" in project.read_text(encoding="utf-8")
    assert code == 2
    assert "not available" in out
    assert "was not" in out


def test_remove_drops_the_extra(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Removing a scanner takes its extra off the requirement and keeps the pin."""
    project = _project(tmp_path, "petasos[prompt-guard]==0.4.0")
    code, out = _run(["scanner", "remove", "PromptGuard", "--home", str(tmp_path)], capsys)
    text = project.read_text(encoding="utf-8")
    assert "petasos==0.4.0" in text
    assert "prompt-guard" not in text
    assert "removed" in out
    assert code == 2


def test_add_semgrep_is_refused_inside_hermes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Semgrep cannot run inside Hermes, so add does not change the dependency list."""
    project = _project(tmp_path)
    before = project.read_text(encoding="utf-8")
    code, out = _run(["scanner", "add", "semgrep", "--home", str(tmp_path)], capsys)

    assert code == 2
    assert out.endswith(
        ")\nSemgrep cannot run inside Hermes yet, so it was not added. "
        "It would not check any code.\n"
    )
    assert "risky code" not in out
    assert project.read_text(encoding="utf-8") == before


def test_remove_semgrep_still_drops_the_extra(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Removing Semgrep still edits the dependency list."""
    project = _project(tmp_path, "petasos[semgrep]==0.4.0")
    code, out = _run(["scanner", "remove", "semgrep", "--home", str(tmp_path)], capsys)
    text = project.read_text(encoding="utf-8")

    assert "petasos==0.4.0" in text
    assert "semgrep" not in text
    assert "removed" in out
    assert code == 2


def test_add_semgrep_is_allowed_when_hermes_can_run_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The one fact, patched true, lets add name Semgrep in the dependency list."""
    project = _project(tmp_path)
    monkeypatch.setattr(semgrep_host, "semgrep_can_run", lambda: True)
    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.republish",
        lambda: (True, "Hermes rebuilt the environment a new process runs."),
    )
    code, out = _run(["scanner", "add", "semgrep", "--home", str(tmp_path)], capsys)

    assert code == 0
    assert "petasos[semgrep]==0.4.0" in project.read_text(encoding="utf-8")
    assert "Restart Hermes" in out


def test_add_without_a_plugin_names_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """There is nothing to edit until the plugin is installed."""
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert "not installed" in out
    assert f"petasos hermes install --home {tmp_path}" in out


def test_install_output_names_the_development_route(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run says this is the development install and names the wheel."""
    code, out = _run(["hermes", "install", "--home", str(tmp_path), "--dry-run"], capsys)
    assert code == 0
    assert "development install" in out
    assert wheel_filename() in out
    assert "published release" in out
    assert "Dry run" in out


def test_an_already_listed_scanner_keeps_its_list_and_still_gets_its_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The list can name a scanner whose environment never got built.

    An earlier add may have written the list and then failed in the rebuild, so
    a repeated add has to ask Hermes again before it prepares anything.
    """
    from petasos.scanners.prepare import PrepareResult

    project = _project(tmp_path, "petasos[presidio]==0.4.0")
    before = project.read_bytes()
    order: list[str] = []

    def rebuild() -> tuple[bool, str]:
        order.append("environment")
        return True, "New environment ready."

    def prepare(home: Path, spec: object, **_: object) -> PrepareResult:
        order.append("prepare")
        return PrepareResult("ready", "The English model is ready.")

    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", rebuild)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.prepare_in_runtime", prepare)
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert code == 0
    assert project.read_bytes() == before
    assert order == ["environment", "prepare"]
    assert "The English model is ready." in out


def test_a_repeated_add_reports_an_environment_that_still_cannot_be_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, "petasos[presidio]==0.4.0")

    def prepare(home: Path, spec: object, **_: object) -> object:
        raise AssertionError("nothing to prepare in an environment that was not built")

    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.republish", lambda: (False, "Hermes could not build it.")
    )
    monkeypatch.setattr("petasos.hermes.scanners_cmd.prepare_in_runtime", prepare)
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert "Hermes could not build it." in out


def test_presidio_prepare_failure_returns_two_after_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from petasos.scanners.prepare import PrepareResult

    _project(tmp_path)
    rebuilt = False

    def rebuild() -> tuple[bool, str]:
        nonlocal rebuilt
        rebuilt = True
        return True, "New environment ready."

    def prepare(home: Path, spec: object, **_: object) -> PrepareResult:
        assert rebuilt
        return PrepareResult("offline", "Connect to the network and run scanner add presidio.")

    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", rebuild)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.prepare_in_runtime", prepare)
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert "network" in out
    assert "Restart Hermes" not in out


@pytest.mark.parametrize("action", ["add", "remove"])
@pytest.mark.parametrize("stopped", [False, True])
def test_a_list_hermes_did_not_build_is_put_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    action: str,
    stopped: bool,
) -> None:
    """Left behind, it would take effect at some later change to another plugin."""
    project = _project(
        tmp_path, "petasos==0.4.0" if action == "add" else "petasos[presidio]==0.4.0"
    )
    before = project.read_bytes()

    def rebuild() -> tuple[bool, str]:
        assert project.read_bytes() != before
        if stopped:
            raise KeyboardInterrupt
        return False, "Hermes did not rebuild the environment: no route to host"

    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", rebuild)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.load_module", lambda name: object())
    code, out = _run(["scanner", action, "presidio", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert project.read_bytes() == before
    assert ("no route to host" in out) is not stopped
    assert f"scanner {action} presidio --home {tmp_path}" in out


@pytest.mark.parametrize(
    ("state", "undo"),
    [
        ("interrupted", True),
        ("offline", True),
        ("check_stopped", False),
        ("stopped", False),
        ("runtime_missing", False),
    ],
)
def test_packages_without_a_model_name_the_way_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state: str,
    undo: bool,
) -> None:
    from petasos.scanners.prepare import PrepareResult

    _project(tmp_path)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", lambda: (True, "Rebuilt."))
    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.prepare_in_runtime",
        lambda home, spec, **_: PrepareResult(state, "Setup stopped."),
    )
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert (f"scanner remove presidio --home {tmp_path}" in out) is undo


@pytest.mark.parametrize("state", ["needs_token", "terms_required", "token_rejected"])
@pytest.mark.parametrize(("listed", "undone"), [(False, True), (False, False), (True, False)])
def test_waiting_for_access_leaves_no_check_that_cannot_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state: str,
    listed: bool,
    undone: bool,
) -> None:
    """Meta can take days, and Hermes would hold tool calls for all of them."""
    from petasos.scanners.prepare import PrepareResult

    project = _project(tmp_path, "petasos[presidio]==0.4.0" if listed else "petasos==0.4.0")
    before = project.read_bytes()
    built: list[bytes] = []

    def rebuild() -> tuple[bool, str]:
        built.append(project.read_bytes())
        return len(built) == 1 or undone, "Rebuilt."

    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", rebuild)
    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.prepare_in_runtime",
        lambda home, spec, **_: PrepareResult(state, "Ask Meta for access."),
    )
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert "Ask Meta for access." in out
    # An addition that was there before this command is not this command's to undo.
    assert len(built) == (1 if listed else 2)
    assert project.read_bytes() == before
    assert ("was not added" in out) is undone
    assert (f"scanner remove presidio --home {tmp_path}" in out) is not undone
    assert ("is added and waits for" in out) is listed


def _set_to_required(home: Path) -> None:
    (home / "config.yaml").write_text(
        "plugins:\n  entries:\n    petasos:\n      settings:\n        overrides:\n"
        "          scanners:\n            presidio:\n              enabled: 'on'\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("action", ["add", "remove"])
def test_a_required_scanner_is_let_go_by_its_setting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    action: str,
) -> None:
    """Without its packages a required check still fails, so removing them frees nobody."""
    from petasos.scanners.prepare import PrepareResult
    from petasos.scanners.registry import BuildContext, compose, is_registered

    _project(tmp_path, "petasos==0.4.0" if action == "add" else "petasos[presidio]==0.4.0")
    _set_to_required(tmp_path)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", lambda: (True, "Rebuilt."))
    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.prepare_in_runtime",
        lambda home, spec, **_: PrepareResult("offline", "The download is offline."),
    )
    _code, out = _run(["scanner", action, "presidio", "--home", str(tmp_path)], capsys)
    assert f"config set scanners.presidio.enabled off --home {tmp_path}" in out
    assert "scanner remove" not in out
    assert "will be left out of the checks" not in out

    config = resolve({"overrides": {"scanners": {"presidio": {"enabled": "off"}}}}).config
    status = next(s for s in compose(config, BuildContext()).statuses if s.id == "presidio")
    assert not is_registered(status.state)


@pytest.mark.parametrize("presses", [1, 2])
def test_the_setup_process_answers_the_first_ctrl_c(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, presses: int
) -> None:
    import json
    import signal
    import subprocess

    from petasos.hermes.environment import Runtime
    from petasos.hermes.scanner_setup import prepare_in_runtime
    from petasos.scanners.registry import spec_for

    def child(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        for _ in range(presses):
            signal.raise_signal(signal.SIGINT)
        answer = {"state": "check_stopped", "sentence": "The model is in place."}
        return subprocess.CompletedProcess(argv, 2, json.dumps(answer))

    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(tmp_path / "python")
    )
    monkeypatch.setattr("petasos.hermes.scanner_setup.subprocess.run", child)
    spec = spec_for("presidio")
    assert spec is not None
    before = signal.getsignal(signal.SIGINT)
    assert prepare_in_runtime(tmp_path, spec).state == ("check_stopped", "stopped")[presses - 1]
    assert signal.getsignal(signal.SIGINT) is before


def test_a_second_scanner_change_waits_for_the_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both would put the list back as they found it, and the second found it changed."""
    project = _project(tmp_path)
    before = project.read_bytes()
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(tmp_path / "models"))
    seen: list[tuple[int, str]] = []

    def rebuild() -> tuple[bool, str]:
        changed = project.read_bytes()
        # Another terminal can keep its models somewhere else.
        monkeypatch.setenv("PETASOS_MODEL_DIR", str(tmp_path / "other models"))
        seen.append(change_scanner(tmp_path, "presidio", present=True)[::-1])
        assert project.read_bytes() == changed
        raise KeyboardInterrupt

    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", rebuild)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.load_module", lambda name: object())
    assert _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)[0] == 2
    ((code, out),) = seen
    assert code == 2
    assert "Another command is installing Petasos or changing its scanners" in out
    assert project.read_bytes() == before


def test_no_scanner_changes_where_no_lock_file_can_be_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lock is in the home every profile shares, so that is where it is blocked."""
    profile = tmp_path / "profiles" / "coder"
    project = _project(profile, "petasos[presidio]==0.4.0")
    before = project.read_bytes()
    lock = tmp_path / "petasos-scanners.lock"
    lock.mkdir()
    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", lambda: pytest.fail("rebuilt"))
    argv = ["scanner", "remove", "presidio", "--home", str(profile)]
    code, out = _run(argv, capsys)
    assert code == 2 and project.read_bytes() == before
    assert "Nothing was changed" in out and str(lock) in out
    assert out.rstrip().endswith(command("scanner remove presidio", home=profile))


@pytest.mark.parametrize("first", ["the link", "the folder behind it"])
def test_a_linked_profile_is_one_profile_from_either_home(tmp_path: Path, first: str) -> None:
    """Each path leads to another shared home, and both change the same list."""
    behind = tmp_path / "b" / "profiles" / "dev"
    behind.mkdir(parents=True)
    link = tmp_path / "a" / "profiles" / "dev"
    link.parent.mkdir(parents=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(behind), str(link))
    else:
        link.symlink_to(behind, target_is_directory=True)
    one, other = (link, behind) if first == "the link" else (behind, link)
    with change_lock(one), pytest.raises(ChangeBlocked), change_lock(other):
        pytest.fail("both at once")
    # Neither one is left locked.
    with change_lock(other):
        pass


def test_nobody_types_a_token_for_a_command_that_has_to_wait(
    tmp_path: Path,
    model_folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _project(tmp_path)
    monkeypatch.setattr("petasos.hermes.scanner_setup.terminal_attached", lambda: True)
    monkeypatch.setattr(
        "petasos.scanners.prompt_guard_model.getpass.getpass", lambda _prompt: pytest.fail("asked")
    )
    with change_lock(tmp_path):
        code, out = _run(["scanner", "add", "prompt_guard", "--home", str(tmp_path)], capsys)
    assert code == 2 and "can take several minutes" in out


_MIRROR = "https://made-up-user:made-up-pass@mirror.example:8443/made-up-path?key=made-up-key"


@pytest.fixture
def model_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where PromptGuard's one-file stand-in model belongs, with no token stored."""
    from petasos.scanners import prompt_guard
    from petasos.scanners.model_check import ModelFile

    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    for name in ("HF_HUB_CACHE", "HF_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    files = (ModelFile("config.json", 2, hashlib.sha256(b"{}").hexdigest()),)
    monkeypatch.setattr(prompt_guard, "MODEL_FILES", files)
    monkeypatch.setattr("petasos.hermes.scanner_setup.terminal_attached", lambda: False)
    monkeypatch.setattr("petasos.hermes.scanner_setup.profile_secrets", lambda home: {})
    return Path(prompt_guard._snapshot_dir())


@pytest.mark.parametrize("stored", [False, True])
@pytest.mark.parametrize("terminal", [False, True])
def test_a_mirror_is_named_by_its_host_before_anything_is_installed(
    tmp_path: Path,
    model_folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    terminal: bool,
    stored: bool,
) -> None:
    """Its address can hold a password, and it never gets Hermes's stored token."""
    project = _project(tmp_path)
    before = project.read_bytes()
    monkeypatch.setenv("HF_ENDPOINT", _MIRROR)
    monkeypatch.setattr("petasos.hermes.scanner_setup.terminal_attached", lambda: terminal)
    if stored:
        monkeypatch.setattr(
            "petasos.hermes.scanner_setup.profile_secrets", lambda home: {"HF_TOKEN": "synthetic"}
        )
    prompts: list[str] = []

    def decline(prompt: str) -> str:
        prompts.append(prompt + capsys.readouterr().err)
        return ""

    monkeypatch.setattr("petasos.scanners.prompt_guard_model.getpass.getpass", decline)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", lambda: pytest.fail("installed"))
    code, out = _run(["scanner", "add", "prompt_guard", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert project.read_bytes() == before
    assert "mirror.example" in out and "unset HF_ENDPOINT" in out
    assert "Then set Hermes's" not in out
    assert len(prompts) == terminal
    for shown in prompts:
        assert "mirror.example" in shown
        # Not a page to make a token at that this server would refuse.
        assert "huggingface.co" not in shown
    assert "made-up" not in out + "".join(prompts) + caplog.text


def test_a_mirror_password_is_in_no_failure_of_the_setup_process(
    tmp_path: Path, model_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from petasos.hermes.environment import Runtime
    from petasos.hermes.scanner_setup import prepare_in_runtime
    from petasos.scanners.registry import spec_for

    spec = spec_for("prompt_guard")
    assert spec is not None
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(tmp_path / "python")
    )
    for error in (OSError(_MIRROR), ValueError(_MIRROR), subprocess.TimeoutExpired(_MIRROR, 1)):

        def child(*args: object, error: Exception = error, **kwargs: object) -> None:
            raise error

        monkeypatch.setattr("petasos.hermes.scanner_setup.subprocess.run", child)
        result = prepare_in_runtime(tmp_path, spec, env={"HF_ENDPOINT": _MIRROR})
        assert result.state == "failed"
        assert "made-up" not in result.sentence


@pytest.mark.parametrize(
    ("endpoint", "shown"),
    [
        ("https://mirror.example/hub", "mirror.example"),
        (_MIRROR, "mirror.example"),
        # A password that was not escaped makes the start of the address look like the host.
        ("https://made-up-user:made/up@mirror.example", "another server"),
        ("https://made-up?pass@mirror.example", "another server"),
        ("https://made-up#pass@mirror.example", "another server"),
        ("made-up-user:made-up-pass@mirror.example", "another server"),
        ("https://[made-up", "another server"),
        ("https://mirror\x1b.example", r"mirror\x1b.example"),
        ("", "another server"),
    ],
)
def test_only_the_host_of_an_address_is_shown(endpoint: str, shown: str) -> None:
    from petasos.scanners.credentials import shown_host

    assert shown_host(endpoint) == shown


@pytest.mark.parametrize("damaged", [False, True])
def test_a_damaged_prompt_guard_file_needs_the_token_too(
    tmp_path: Path, model_folder: Path, damaged: bool
) -> None:
    from petasos.hermes.scanner_setup import before_packages
    from petasos.scanners.prepare import PrepareResult
    from petasos.scanners.registry import spec_for

    model_folder.mkdir(parents=True)
    (model_folder / "config.json").write_bytes(b"[]" if damaged else b"{}")
    spec = spec_for("prompt_guard")
    assert spec is not None
    found = before_packages(tmp_path, spec)
    assert (isinstance(found, PrepareResult) and found.state == "needs_token") is damaged


@pytest.mark.parametrize("damaged", [False, True])
@pytest.mark.parametrize("answer", [None, "", "synthetic-typed-token"])
def test_prompt_guard_gets_its_token_before_anything_is_installed(
    tmp_path: Path,
    model_folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str | None,
    damaged: bool,
) -> None:
    """Its packages without its model would make Hermes hold tool calls.

    ``None`` is a command with no terminal to ask at.
    """
    from petasos.scanners.prepare import PrepareResult

    project = _project(tmp_path)
    before = project.read_bytes()
    if damaged:
        model_folder.mkdir(parents=True)
        (model_folder / "config.json").write_bytes(b"[]")
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.terminal_attached", lambda: answer is not None
    )
    steps: list[str] = []

    def ask(prompt: str) -> str:
        assert "huggingface.co/settings/tokens" in capsys.readouterr().err
        steps.append("asked")
        return answer or ""

    def rebuild() -> tuple[bool, str]:
        steps.append("installed")
        return True, "Rebuilt."

    def prepare(home: Path, spec: object, *, typed: str | None) -> PrepareResult:
        steps.append(f"prepared with {typed}")
        return PrepareResult("ready", "PromptGuard's model is ready.")

    monkeypatch.setattr("petasos.scanners.prompt_guard_model.getpass.getpass", ask)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", rebuild)
    monkeypatch.setattr("petasos.hermes.scanners_cmd.prepare_in_runtime", prepare)
    code, out = _run(["scanner", "add", "prompt_guard", "--home", str(tmp_path)], capsys)
    if answer:
        assert (code, steps) == (0, ["asked", "installed", f"prepared with {answer}"])
        assert answer not in out
        return
    assert (code, steps) == (2, [] if answer is None else ["asked"])
    assert project.read_bytes() == before
    assert "huggingface.co/meta-llama" in out
    assert f"scanner add prompt_guard --home {tmp_path}" in out


@pytest.mark.parametrize("endpoint", ["", "https://mirror.example"])
def test_a_typed_token_reaches_only_the_setup_process(
    tmp_path: Path, model_folder: Path, monkeypatch: pytest.MonkeyPatch, endpoint: str
) -> None:
    """Whoever typed it read where it goes. A rejection does not blame Hermes's own token."""
    import json
    import os
    import subprocess

    from petasos.hermes.environment import Runtime
    from petasos.hermes.scanner_setup import prepare_in_runtime
    from petasos.scanners.registry import spec_for

    typed = "synthetic-typed-token"

    def child(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert kwargs["env"]["HF_TOKEN"] == typed
        assert typed not in argv
        said = {"state": "token_rejected", "sentence": "Hugging Face rejected the HF_TOKEN token."}
        return subprocess.CompletedProcess(argv, 2, json.dumps(said))

    monkeypatch.setattr("petasos.hermes.scanner_setup.subprocess.run", child)
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(tmp_path / "python")
    )
    spec = spec_for("prompt_guard")
    assert spec is not None
    result = prepare_in_runtime(tmp_path, spec, typed=typed, env={"HF_ENDPOINT": endpoint})
    assert result.sentence == "Hugging Face rejected the entered token."
    assert typed not in os.environ.values()


def test_runtime_prepare_uses_new_python_and_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import subprocess

    from petasos.hermes.environment import Runtime
    from petasos.hermes.scanner_setup import prepare_in_runtime
    from petasos.scanners.registry import spec_for

    python = tmp_path / "new python"
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(python)
    )

    def child(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert argv[0] == str(python)
        assert argv[1:7] == ["-I", "-m", "petasos", "scanner", "prepare", "presidio"]
        assert "profile-private-token" not in argv
        env = kwargs["env"]
        # Presidio downloads nothing from the Hub: no token name reaches it, neither
        # the caller's nor the profile's.
        assert isinstance(env, dict) and "HF_TOKEN" not in env
        assert "HUGGING_FACE_HUB_TOKEN" not in env
        return subprocess.CompletedProcess(
            argv, 0, json.dumps({"state": "ready", "sentence": "Presidio is ready."})
        )

    monkeypatch.setattr("petasos.hermes.scanner_setup.subprocess.run", child)
    spec = spec_for("presidio")
    assert spec is not None
    (tmp_path / ".env").write_text("HF_TOKEN=profile-private-token\n", encoding="utf-8")
    caller = {"HF_TOKEN": "caller-token", "HUGGING_FACE_HUB_TOKEN": "caller-token"}
    assert prepare_in_runtime(tmp_path, spec, env=caller).ready
