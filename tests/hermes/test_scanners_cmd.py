"""The scanner command names a scanner, and says what happens next."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.cli import main
from petasos.hermes import semgrep_host
from petasos.hermes.wheel import wheel_filename

if TYPE_CHECKING:
    from pathlib import Path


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
        lambda home, spec: PrepareResult("ready", "PromptGuard's model is ready."),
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
    assert out == (
        "Semgrep cannot run inside Hermes yet, so it was not added. It would not check any code.\n"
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
    assert "released" in out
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

    def prepare(home: Path, spec: object) -> PrepareResult:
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

    def prepare(home: Path, spec: object) -> object:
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

    def prepare(home: Path, spec: object) -> PrepareResult:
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
    ("state", "undo"), [("interrupted", True), ("needs_token", True), ("runtime_missing", False)]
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
        lambda home, spec: PrepareResult(state, "Setup stopped."),
    )
    code, out = _run(["scanner", "add", "presidio", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert (f"scanner remove presidio --home {tmp_path}" in out) is undo


@pytest.mark.parametrize("terminal", [False, True])
def test_prompt_guard_without_a_token_says_so_before_it_installs_anything(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    terminal: bool,
) -> None:
    """Its packages without its model would make Hermes hold tool calls."""
    from petasos.scanners.prepare import PrepareResult

    project = _project(tmp_path)
    before = project.read_bytes()
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr("petasos.hermes.scanner_setup.terminal_attached", lambda: terminal)
    monkeypatch.setattr("petasos.hermes.scanner_setup.profile_secrets", lambda home: {})
    built: list[str] = []

    def rebuild() -> tuple[bool, str]:
        # A person has read what is needed by now, and can still stop.
        assert "huggingface.co/settings/tokens" in capsys.readouterr().err
        built.append("environment")
        return True, "Rebuilt."

    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", rebuild)
    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.prepare_in_runtime",
        lambda home, spec: PrepareResult("ready", "PromptGuard's model is ready."),
    )
    code, out = _run(["scanner", "add", "prompt_guard", "--home", str(tmp_path)], capsys)
    if terminal:
        assert (code, built) == (0, ["environment"])
        return
    assert (code, built) == (2, [])
    assert project.read_bytes() == before
    assert "huggingface.co/meta-llama" in out
    assert f"scanner add prompt_guard --home {tmp_path}" in out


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
