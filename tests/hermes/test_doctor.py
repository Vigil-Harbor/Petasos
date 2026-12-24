"""Doctor reports what is protecting a profile, and what to do when it is not."""

from __future__ import annotations

import base64
import json
import sys
from typing import TYPE_CHECKING, Any

import pytest

import petasos
from petasos.cli import main
from petasos.config.layers import LEVELS, ROLES
from petasos.config.migrate import migrate
from petasos.enforce.types import ApprovalGrant
from petasos.hermes.doctor import examine, hermes_view, render_json, render_text
from tests.hermes.conftest import enabled_config, healthy_home, write_config, write_plugin

if TYPE_CHECKING:
    from pathlib import Path


def _run(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, str]:
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    code = main(argv)
    return code, capsys.readouterr().out


def test_healthy_install_is_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Defaults, with the plugin on, are protected. The report says so in plain words."""
    home = healthy_home(tmp_path, monkeypatch)
    code, out = _run(monkeypatch, ["doctor", "--home", str(home), "--verbose"], capsys)

    assert code == 0
    assert "Protected. Petasos is checking tool calls for this agent." in out
    assert f"Petasos {petasos.__version__}" in out
    assert "Python" in out
    assert "Hermes 0.23.1 is new enough" in out
    assert "plugin files are in place" in out
    assert "plugin description matches" in out
    assert "set to run the Petasos plugin" in out
    assert "Hermes accepted the plugin files" in out
    assert "Job: general" in out
    assert "Strictness: balanced" in out
    assert "session secret is not set" in out
    assert "hash key is not set" in out
    assert "built-in text checks are running" in out
    assert "not installed" in out
    assert "turned off" in out
    assert "Hermes's smart approval judges a risky command first" in out
    assert "Open. The agent can change guardrails with a fresh approval." in out
    assert "30 minutes" in out
    assert "places an agent could change" in out
    assert "No injection scanner is active" not in out
    assert "pip install" not in out
    assert "petasos scanner add prompt_guard" in out
    assert "The Petasos tab should appear" in out


def test_fresh_home_is_not_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A home with nothing installed names the missing plugin and the install command."""
    code, out = _run(monkeypatch, ["doctor", "--home", str(tmp_path)], capsys)

    assert code == 2
    assert "Not protected." in out
    assert "Hermes is not installed in this Python" in out
    assert "hermes petasos doctor" in out
    assert "plugin is not installed" in out
    assert f"petasos hermes install --home {tmp_path}" in out
    assert "not turned on in Hermes" in out


def test_two_problems_are_both_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A switched-off plugin and a bad job are both named, with a next step for each."""
    write_plugin(tmp_path)
    write_config(
        tmp_path,
        "plugins:\n"
        "  enabled:\n"
        "    - petasos\n"
        "  disabled:\n"
        "    - petasos\n"
        "  entries:\n"
        "    petasos:\n"
        "      settings:\n"
        "        role: nope\n",
    )
    code, out = _run(monkeypatch, ["doctor", "--home", str(tmp_path)], capsys)

    assert code == 2
    assert "Not protected." in out
    assert "switched-off list" in out
    assert "hermes plugins enable petasos" in out
    assert "nope" in out
    assert "keeps the last settings it accepted" in out
    assert "general, coding, research, support, or admin" in out


def test_a_missing_settings_block_says_a_running_petasos_keeps_its_last_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No stored block is still protected, and the report says what a running copy uses."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, "plugins:\n  enabled:\n    - petasos\n")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home), "--verbose"], capsys)

    assert code == 0
    assert "No Petasos settings are stored" in out
    assert "keeps the last settings it accepted" in out


def test_manifest_mismatch_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A description that still names Petasos, but is not this version, is a warning."""
    home = healthy_home(tmp_path, monkeypatch)
    path = home / "plugins" / "petasos" / "plugin.yaml"
    edited = path.read_text(encoding="utf-8").replace("balanced", "balanced ")
    path.write_text(edited, encoding="utf-8")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "Protected, with warnings." in out
    assert "does not match this version" in out
    assert f"petasos hermes install --home {home}" in out


def test_damaged_manifest_is_not_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A description Hermes cannot use is named as the reason the plugin may not load."""
    home = healthy_home(tmp_path, monkeypatch)
    manifest = home / "plugins" / "petasos" / "plugin.yaml"
    manifest.write_text("this is not a plugin\n", encoding="utf-8")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 2
    assert "damaged" in out
    assert f"petasos hermes install --home {home}" in out


def test_foreign_init_is_not_petasos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A directory whose Python file is not ours is not treated as installed."""
    target = tmp_path / "plugins" / "petasos"
    target.mkdir(parents=True)
    (target / "__init__.py").write_text("MemoryProvider = 1\n", encoding="utf-8")
    (target / "plugin.yaml").write_text(
        "name: petasos\nversion: '0'\ndescription: x\n",
        encoding="utf-8",
    )
    write_config(tmp_path, enabled_config())
    _code, out = _run(monkeypatch, ["doctor", "--home", str(tmp_path)], capsys)

    assert "would make Hermes skip it" in out or "not Petasos" in out


def test_protection_off_is_not_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A valid switch set to off means tool calls are not checked."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config().replace("enabled: true", "enabled: false", 1))
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 2
    assert "Protection is off." in out
    assert "not checked until protection is turned on" in out
    assert "Turn protection on" in out


def test_old_settings_nobody_converted_point_at_migrate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With only the old section, the report says those settings are not in use."""
    write_plugin(tmp_path)
    write_config(
        tmp_path,
        "plugins:\n  enabled:\n    - petasos\npetasos:\n  profile_name: admin\n",
    )
    from tests.hermes.conftest import patch_hermes_ok

    patch_hermes_ok(monkeypatch)
    code, out = _run(monkeypatch, ["doctor", "--home", str(tmp_path)], capsys)

    assert code == 1
    assert "settings from Petasos 0.5 are not in use" in out
    assert "Job: general" in out
    assert f"Next: petasos config migrate --home {tmp_path}" in out


def test_old_settings_that_were_converted_stop_being_a_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The step that converts them must not be asked for again once it worked."""
    home = healthy_home(tmp_path, monkeypatch)
    old = {"enabled": True, "profile_name": "general", "fail_mode": "closed"}
    config: dict[str, Any] = {
        "plugins": {"enabled": ["petasos"], "entries": {"petasos": {"settings": {}}}},
        "petasos": old,
    }
    stored = config["plugins"]["entries"]["petasos"]
    stored["settings"] = dict(migrate(old).settings)
    write_config(home, json.dumps(config))
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)
    assert code == 0
    assert "config migrate" not in out
    assert "is not read any more" in out

    # Something chosen since the upgrade is not the conversion.
    stored["settings"] = {"overrides": {"scanners": {"timeout_seconds": 5.0}}}
    write_config(home, json.dumps(config))
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)
    assert code == 1
    assert "Some of your settings from Petasos 0.5 are not in use" in out
    assert "fail_mode" in out and "is not read any more" not in out
    assert f"Next: petasos config migrate --home {home}" in out


@pytest.mark.parametrize("carried_over", [True, False])
@pytest.mark.parametrize("found", [{}, None])
@pytest.mark.parametrize(
    ("key", "env"),
    [("session_secret", "PETASOS_SESSION_SECRET"), ("hash_key", "PETASOS_HASH_KEY")],
)
def test_doctor_does_not_send_a_person_to_delete_a_secret_s_only_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    key: str,
    env: str,
    found: dict[str, str] | None,
    carried_over: bool,
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    old = {"fail_mode": "closed", key: "synthetic-never-sent"}
    settings = migrate(old).settings if carried_over else {"level": "strict"}
    entry = {"petasos": {"settings": dict(settings)}}
    plugins = {"enabled": ["petasos"], "entries": entry}
    write_config(home, json.dumps({"plugins": plugins, "petasos": old}))
    monkeypatch.setattr("petasos.hermes.doctor_settings.profile_secrets", lambda *_args: found)
    argv = ["doctor", "--home", str(home)]
    code, out = _run(monkeypatch, argv, capsys)
    assert code == 1
    assert "Do not delete the old petasos: section yet" in out and f"Set {env} in" in out
    assert "Delete it when" not in out and "do not want the old ones" not in out
    assert "synthetic-never-sent" not in out

    # Once Hermes has it, the section is clutter again.
    monkeypatch.setattr(
        "petasos.hermes.doctor_settings.profile_secrets",
        lambda *_args: {env: "synthetic-never-sent"},
    )
    out = _run(monkeypatch, argv, capsys)[1]
    assert "Do not delete" not in out
    assert ("Delete it when" if carried_over else "do not want the old ones") in out
    assert "synthetic-never-sent" not in out


def test_a_plugin_from_0_5_is_named_and_the_step_replaces_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    entry = home / "plugins" / "petasos" / "__init__.py"
    entry.write_text("from petasos._types import Severity\n", encoding="utf-8")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 2
    assert "is from Petasos 0.5" in out
    assert f"Next: petasos hermes install --home {home}" in out


def test_the_default_report_is_short_and_repeats_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stranger's first report: the verdict, each problem once, each command once."""
    monkeypatch.setattr("petasos.hermes.host.load_module", lambda _name: None)
    code, out = _run(monkeypatch, ["doctor", "--home", str(tmp_path)], capsys)
    lines = [line.strip() for line in out.splitlines() if line.strip()]

    assert code == 2
    assert len(lines) == len(set(lines))
    assert len(lines) <= 16
    steps = [line for line in lines if line.startswith("Next: ")]
    assert len(steps) == 2
    # Installing comes before asking the command that only an install provides.
    assert "hermes install" in steps[0] and "hermes petasos doctor" in steps[1]
    assert "doctor --verbose" in lines[-1]


def test_a_protected_report_says_what_is_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role="coding", level="strict"))
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 0
    assert "Job: coding. Strictness: strict." in out
    assert "Checks in use: Basic checks." in out
    assert "What to do" not in out


def test_a_warning_with_nothing_to_run_is_still_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    text = enabled_config().replace("    - petasos\n", "    - petasos\n    - security-guidance\n")
    write_config(home, text)
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "security-guidance's note is left out" in out


def test_env_placeholder_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ${NAME} in a setting is named, because Hermes would replace it on read."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(
        home,
        "plugins:\n"
        "  enabled:\n"
        "    - petasos\n"
        "  entries:\n"
        "    petasos:\n"
        "      settings:\n"
        "        role: ${ROLE_NAME}\n",
    )
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "${ROLE_NAME}" in out
    assert "plain text" in out or "Write the value itself" in out


def test_secret_values_are_never_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Set secrets are reported as set. The values do not appear."""
    home = healthy_home(tmp_path, monkeypatch)
    session = base64.b64encode(b"session-secret-value").decode("ascii")
    (home / ".env").write_text(
        f"PETASOS_SESSION_SECRET={session}\nPETASOS_HASH_KEY=hash-secret-value\n",
        encoding="utf-8",
    )
    code, out = _run(monkeypatch, ["doctor", "--json", "--home", str(home)], capsys)

    assert code == 0
    assert "session-secret-value" not in out
    assert session not in out
    assert "hash-secret-value" not in out
    payload = json.loads(out)
    assert payload["verdict"] == "protected"
    assert payload["exit_code"] == 0
    wanted = {"session_secret", "hash_key"}
    secrets = {row["id"]: row for row in payload["checks"] if row["id"] in wanted}
    assert secrets["session_secret"]["summary"].startswith("The session secret is set")
    assert secrets["hash_key"]["summary"].startswith("The hash key is set")


def test_unreadable_session_secret_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A session secret that is not base64 is named, without printing the value."""
    home = healthy_home(tmp_path, monkeypatch)
    (home / ".env").write_text("PETASOS_SESSION_SECRET=not base64!\n", encoding="utf-8")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "cannot read it" in out
    assert "not base64!" not in out
    assert "base64" in out


def test_hash_key_is_required_when_hiding_uses_a_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Hashed hiding without the key names the missing environment variable."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(
        home,
        "plugins:\n"
        "  enabled:\n"
        "    - petasos\n"
        "  entries:\n"
        "    petasos:\n"
        "      settings:\n"
        "        enabled: true\n"
        "        role: general\n"
        "        level: balanced\n"
        "        overrides:\n"
        "          anonymization:\n"
        "            mode: hash\n",
    )
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "hash key is not set" in out
    assert "PETASOS_HASH_KEY" in out
    assert "settings form" in out


def test_unavailable_scanner_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A check that was asked for and cannot run is named, with what to do."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(
        home,
        "plugins:\n"
        "  enabled:\n"
        "    - petasos\n"
        "  entries:\n"
        "    petasos:\n"
        "      settings:\n"
        "        enabled: true\n"
        "        role: general\n"
        "        level: balanced\n"
        "        overrides:\n"
        "          scanners:\n"
        "            semgrep:\n"
        '              enabled: "on"\n',
    )
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "Semgrep cannot run inside Hermes yet." in out
    assert "It is set to Required, so tool calls that change things wait for a person." in out
    assert "petasos config set scanners.semgrep.enabled off" in out
    assert "semgrep.host_lifecycle_unavailable" not in out
    assert "lifecycle" not in out.casefold()


def test_approve_without_a_person_is_called_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A job that asks for confirmation says so when Hermes would not ask."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role="coding"))
    monkeypatch.setattr(
        "petasos.hermes.host.approval_grant",
        lambda: ApprovalGrant(mode_off=True),
    )
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "confirm" in out
    assert "without asking" in out
    assert "approvals are turned off" in out


def test_approve_asks_when_hermes_would_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """When Hermes would ask, the report says a missing person means a refusal."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role="coding"))
    monkeypatch.setattr(
        "petasos.hermes.host.approval_grant",
        lambda: ApprovalGrant(),
    )
    monkeypatch.setattr("petasos.hermes.host.approval_mode", lambda: "manual")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home), "--verbose"], capsys)

    assert code == 0
    assert "would ask a person" in out
    assert "smart approval" not in out
    assert "refuses the call" in out


def test_approve_names_the_guardian_under_smart_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Under smart approval the report names the guardian and when Petasos asks."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role="coding"))
    monkeypatch.setattr(
        "petasos.hermes.host.approval_grant",
        lambda: ApprovalGrant(),
    )
    monkeypatch.setattr("petasos.hermes.host.approval_mode", lambda: "smart")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home), "--verbose"], capsys)

    assert code == 0
    assert "smart approval judges a risky command first" in out
    assert "Petasos asks a person itself" in out
    assert "refuses the call" in out


def test_missing_hermes_names_this_python(tmp_path: Path) -> None:
    """With Hermes absent, the Hermes line says so and names this interpreter."""
    view = hermes_view()
    assert view.status == "warn"
    assert "not installed" in view.summary
    report = examine(tmp_path, home_reason="the home you named with --home")
    text = render_text(report, verbose=True, color=False)
    assert "not installed in this Python" in text
    assert "hermes petasos doctor" in text
    assert sys.executable in text


def test_old_hermes_fails_the_version_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Hermes older than the plugin's minimum is a failure, with the upgrade step."""

    class _Manifest:
        @staticmethod
        def running_hermes_version() -> str:
            return "0.18.0"

    real = __import__("petasos.hermes.host", fromlist=["load_module"]).load_module

    def load(name: str) -> Any:
        if name == "hermes_cli.plugins_manifest":
            return _Manifest()
        return real(name)

    monkeypatch.setattr("petasos.hermes.host.load_module", load)
    view = hermes_view()
    assert view.status == "fail"
    assert "0.18.0" in view.summary
    assert "0.23.1" in view.next_step


def test_plugin_load_failure_is_quoted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """When Hermes rejects the plugin, the report quotes Hermes and is not protected."""
    write_plugin(tmp_path)
    write_config(tmp_path, enabled_config())

    def view() -> Any:
        from petasos.hermes.doctor import HermesView

        return HermesView(
            status="ok",
            summary="Hermes 0.23.1 is new enough for this plugin.",
            version="0.23.1",
        )

    class _Report:
        ok = False
        failures = ["plugin.yaml missing required field(s): description"]

    class _Validate:
        @staticmethod
        def validate_plugin_dir(path: Path) -> _Report:
            del path
            return _Report()

    real = __import__("petasos.hermes.host", fromlist=["load_module"]).load_module

    def load(name: str) -> Any:
        if name == "hermes_cli.plugin_validate":
            return _Validate()
        return real(name)

    monkeypatch.setattr("petasos.hermes.doctor.hermes_view", view)
    monkeypatch.setattr("petasos.hermes.host.load_module", load)
    code, out = _run(monkeypatch, ["doctor", "--home", str(tmp_path)], capsys)

    assert code == 2
    assert "did not accept the plugin" in out
    assert "missing required field(s): description" in out
    assert "petasos hermes install" in out


def test_yaml_reader_missing_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A config that cannot be parsed because no YAML reader is present says how to run."""
    write_plugin(tmp_path)
    write_config(tmp_path, enabled_config())
    monkeypatch.setattr("petasos.hermes.host.load_module", lambda _name: None)
    code, out = _run(monkeypatch, ["doctor", "--home", str(tmp_path)], capsys)

    assert code == 2
    assert "config file could not be read" in out
    assert "hermes petasos doctor" in out


def test_json_and_verbose_carry_the_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """JSON has the verdict and the checks. Verbose names a path and where a value came from."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role="coding"))
    code, out = _run(monkeypatch, ["doctor", "--json", "--home", str(home)], capsys)
    payload = json.loads(out)
    assert code == 0
    assert payload["verdict"] == "protected"
    assert payload["home"] == str(home)
    assert payload["home_reason"] == "the home you named with --home"
    assert any(row["id"] == "guardrail" for row in payload["checks"])
    assert "plugins/petasos" in " ".join(payload["protected_paths"]).replace("\\", "/")
    origins = {row["path"]: row["origin"] for row in payload["detail"]["resolved"]}
    assert origins["tools.dangerous_posture"] == "role"

    code, verbose = _run(monkeypatch, ["doctor", "--verbose", "--home", str(home)], capsys)
    assert code == 0
    assert "tools.dangerous_posture" in verbose
    assert "role" in verbose
    assert "python_path" in verbose


def test_home_selection_says_which_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no flags, the home is HERMES_HOME when that is set, and the report says so."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    code, out = _run(monkeypatch, ["doctor"], capsys)
    assert code == 2
    assert "HERMES_HOME environment variable" in out
    assert str(tmp_path) in out


def test_profile_flag_selects_the_profile_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--profile names a directory under profiles/, and a path escape is rejected."""
    code, out = _run(
        monkeypatch,
        ["doctor", "--home", str(tmp_path), "--profile", "work"],
        capsys,
    )
    assert code == 2
    assert str(tmp_path / "profiles" / "work") in out
    assert "profile work" in out

    code = main(["doctor", "--home", str(tmp_path), "--profile", "../escape"])
    assert code == 2
    assert "not a single directory name" in capsys.readouterr().err


def test_text_and_json_share_one_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every sentence in the JSON object is the sentence the full report prints."""
    home = healthy_home(tmp_path, monkeypatch)
    report = examine(home, home_reason="the home you named with --home")
    text = render_text(report, verbose=False, color=False)
    verbose = render_text(report, verbose=True, color=False)
    payload = json.loads(render_json(report))
    assert payload["summary"] in text and payload["summary"] in verbose
    assert payload["paths_summary"] in verbose
    for check in payload["checks"]:
        assert check["summary"] in verbose
    for suggestion in payload["suggestions"]:
        assert suggestion in text and suggestion in verbose
    assert payload["protected_paths"]
    assert "Paths protected today" not in text
    assert "Paths protected today" in verbose
    for path in payload["protected_paths"]:
        assert path in verbose


def test_a_redundant_override_is_not_called_custom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An override that matches the role and level is not described as custom."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(
        home,
        "plugins:\n"
        "  enabled:\n"
        "    - petasos\n"
        "  entries:\n"
        "    petasos:\n"
        "      settings:\n"
        "        enabled: true\n"
        "        role: general\n"
        "        level: balanced\n"
        "        overrides:\n"
        "          fail_mode: degraded\n",
    )
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 0
    assert "custom setting" not in out
    payload = json.loads(_run(monkeypatch, ["doctor", "--json", "--home", str(home)], capsys)[1])
    origins = {row["path"]: row["origin"] for row in payload["detail"]["resolved"]}
    assert origins["fail_mode"] == "override"


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("level", LEVELS)
def test_job_explanation_is_short_and_setting_detail_is_verbose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role: str, level: str
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role=role, level=level))
    report = examine(home, home_reason="test")
    settings = next(check for check in report.checks if check.id == "settings")
    plain = render_text(report, verbose=False, color=False)
    verbose = render_text(report, verbose=True, color=False)
    payload = json.loads(render_json(report))
    json_settings = next(check for check in payload["checks"] if check["id"] == "settings")

    assert role in settings.summary and level in settings.summary
    assert len(settings.meaning.splitlines()) == 1
    assert 5 <= len(settings.meaning.split()) <= 25
    assert settings.summary in plain and settings.meaning in verbose
    assert settings.detail
    assert json_settings["detail"] == list(settings.detail)
    for explanation in settings.detail:
        assert explanation not in plain
        assert explanation in verbose


def test_a_real_override_is_explained_in_verbose_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Custom values stay in JSON and verbose output without lengthening the job row."""
    home = healthy_home(tmp_path, monkeypatch)
    write_config(
        home,
        enabled_config(role="coding").replace(
            "overrides: {}", "overrides:\n          fail_mode: closed"
        ),
    )
    report = examine(home, home_reason="test")
    payload = json.loads(render_json(report))
    row = next(row for row in payload["detail"]["resolved"] if row["path"] == "fail_mode")
    assert row["value"] == "closed" and row["origin"] == "override"
    settings = next(check for check in report.checks if check.id == "settings")
    assert len(settings.meaning.splitlines()) == 1

    code, out = _run(monkeypatch, ["doctor", "--verbose", "--home", str(home)], capsys)
    assert code == report.exit_code
    for explanation in settings.detail:
        assert explanation in out


def test_two_result_rewriters_are_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The overlap warns without asking the operator to remove a check."""
    home = healthy_home(tmp_path, monkeypatch)
    text = enabled_config().replace(
        "    - petasos\n",
        "    - security-guidance\n    - petasos\n",
        1,
    )
    write_config(home, text)
    report = examine(home, home_reason="test")
    overlap = next(check for check in report.checks if check.id == "result_notes")
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert overlap.status == "warn"
    assert not overlap.next_step
    assert "hermes plugins disable" not in out
    write_config(home, text.replace("    - security-guidance\n", ""))
    without = examine(home, home_reason="test")
    assert next(check for check in without.checks if check.id == "result_notes").status == "ok"


def test_missing_dashboard_files_mean_no_tab(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A current plugin without the dashboard files warns that the tab will not appear."""
    home = healthy_home(tmp_path, monkeypatch)
    dashboard = home / "plugins" / "petasos" / "dashboard"
    for path in dashboard.iterdir():
        path.unlink()
    code, out = _run(monkeypatch, ["doctor", "--home", str(home)], capsys)

    assert code == 1
    assert "tab will not appear" in out
    assert "manifest.json" in out


def test_colour_is_not_the_only_mark(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Colour wraps the mark. The mark text is still there when colour is on."""
    home = healthy_home(tmp_path, monkeypatch)
    report = examine(home, home_reason="the home you named with --home")
    coloured = render_text(report, verbose=True, color=True)
    plain = render_text(report, verbose=True, color=False)
    assert "[ok]" in coloured
    assert "\033[32m[ok]\033[0m" in coloured
    assert "\033[" not in plain


def test_a_required_scanner_that_is_not_installed_says_so_and_how_to_add_it() -> None:
    from petasos.config.layers import resolve
    from petasos.hermes.doctor_advice import scanner_report

    resolved = resolve({"overrides": {"scanners": {"prompt_guard": {"enabled": "on"}}}})

    checks, _suggestions, rows = scanner_report(resolved)
    text = " ".join(f"{check.summary} {check.meaning} {check.next_step}" for check in checks)
    row = next(item for item in rows if item["id"] == "prompt_guard")

    assert "PromptGuard is turned on but not installed." in text
    assert "installed but cannot be used" not in text
    assert "petasos scanner add prompt_guard" in text
    assert row["reason"] == "PromptGuard is not installed."
    assert "pip install" not in str(row["reason"]) + str(row["fix"])
    assert row["fix"] == "petasos scanner add prompt_guard"


def test_a_scanner_whose_model_is_missing_keeps_its_own_reason() -> None:
    from petasos.hermes.doctor_advice import _scanner_row
    from petasos.scanners.registry import ScannerStatus

    status = ScannerStatus(
        id="prompt_guard",
        state="unavailable",
        reason="PromptGuard model unavailable. Accept the model terms, then download it.",
        extra="prompt-guard",
        detects=frozenset({"injection"}),
        label="PromptGuard",
        missing=True,
    )

    row = _scanner_row(status, {"holds": True, "title": "t", "sentence": "s"})

    assert row["reason"] == status.reason


def test_doctor_explains_loaded_tirith(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from petasos.hermes import plugin

    home = healthy_home(tmp_path, monkeypatch)
    monkeypatch.setattr(plugin, "command_checker", lambda: "Tirith")
    _, out = _run(monkeypatch, ["doctor", "--home", str(home), "--verbose"], capsys)
    assert "Tirith checks shell commands" in out
    assert "pipes to a shell" in out
    assert "decoded commands" in out
    assert "downloaded scripts" in out
    assert "blocking role still blocks" in out
    monkeypatch.setattr(plugin, "command_checker", lambda: None)
    _, out = _run(monkeypatch, ["doctor", "--home", str(home), "--verbose"], capsys)
    assert "Tirith" not in out


def test_verbose_report_lists_the_scanner_folders_and_counts_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.hermes.doctor_support import paths_summary
    from petasos.hermes.plugin import protected_paths
    from petasos.hermes.scanner_paths import scanner_paths
    from petasos.scanners import prompt_guard

    models = tmp_path / "models"
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(models))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    home = healthy_home(tmp_path, monkeypatch)
    report = examine(home, home_reason="the home you named with --home")
    verbose = render_text(report, verbose=True, color=False)
    scanner = scanner_paths()
    repository = prompt_guard.repository_directory()
    assert str(models.resolve()) in scanner and repository in scanner
    for path in scanner:
        assert path in report.protected_paths
        assert f"- {path}" in verbose
    count = len(report.protected_paths)
    monkeypatch.setenv("HERMES_HOME", str(home))
    assert count == len(protected_paths() | scanner)
    assert paths_summary(report.protected_paths) in verbose
