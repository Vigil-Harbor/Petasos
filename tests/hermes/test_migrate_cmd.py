"""Migrate shows the new settings, and writes them only through Hermes."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from petasos.cli import main
from tests.hermes.conftest import write_plugin

if TYPE_CHECKING:
    from pathlib import Path


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_show_prints_settings_and_hides_the_secret(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The readable form, the paste block, and the dropped secret are shown. The value is not."""
    secret = "super-secret-value"
    (tmp_path / "config.yaml").write_text(
        "petasos:\n"
        "  enabled: true\n"
        "  profile_name: code_generation\n"
        f"  session_secret: {secret}\n"
        "  host_id: old-host\n",
        encoding="utf-8",
    )
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path)], capsys)

    assert code == 0
    assert "Job: coding" in out
    assert "role: coding" in out
    assert "level: balanced" in out
    assert "Nothing was written" in out
    assert "session_secret" in out
    assert "PETASOS_SESSION_SECRET" in out
    assert secret not in out
    assert "host_id" in out
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8").count(secret) == 1


def test_write_is_refused_when_something_was_not_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown setting blocks --write until --proceed. The old section stays."""
    (tmp_path / "config.yaml").write_text(
        "petasos:\n  enabled: true\n  not_a_field: 1\n",
        encoding="utf-8",
    )
    calls: list[dict[str, Any]] = []

    def remember(values: dict[str, Any], *, plugin_dir: Path) -> None:
        calls.append({"values": values, "plugin_dir": plugin_dir})

    monkeypatch.setattr("petasos.hermes.migrate_cmd.write_settings", remember)
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path), "--write"], capsys)

    assert code == 2
    assert calls == []
    assert "not_a_field" in out
    assert "Nothing was written" in out
    assert "--proceed" in out
    assert "not_a_field" in (tmp_path / "config.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("line", "saved", "stops"),
    [
        # Hermes supplies its own, and nothing depended on the old value.
        ("host_id: my-agent", {}, False),
        ("session_secret: synthetic-never-sent", {}, True),
        ("hash_key: synthetic-never-sent", {}, True),
        ("hash_key: synthetic-never-sent", {"PETASOS_HASH_KEY": "synthetic-never-sent"}, False),
        ("hash_key:", {}, False),
    ],
)
def test_write_stops_for_a_secret_that_is_only_in_the_old_section(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    line: str,
    saved: dict[str, str],
    stops: bool,
) -> None:
    """The next step is to delete that section, and with it the only copy."""
    write_plugin(tmp_path)
    (tmp_path / "config.yaml").write_text(
        f"petasos:\n  fail_mode: closed\n  {line}\n", encoding="utf-8"
    )
    written: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "petasos.hermes.migrate_cmd.write_settings",
        lambda values, **_kwargs: written.append(values),
    )
    monkeypatch.setattr("petasos.hermes.migrate_cmd.profile_secrets", lambda _home, _names: saved)
    argv = ["config", "migrate", "--home", str(tmp_path), "--write"]
    code, out, _err = _run(argv, capsys)
    assert (code, bool(written)) == ((2, False) if stops else (0, True))
    assert line.partition(":")[0] in out and "synthetic-never-sent" not in out
    if stops:
        assert "Needs a look before storing" in out and "--proceed" in out
        code, out, _err = _run([*argv, "--proceed"], capsys)
        assert code == 0 and written and "synthetic-never-sent" not in out
    # The last line is the one a person acts on.
    key = line.partition(":")[0]
    last = out.rstrip().splitlines()[-1]
    assert last.endswith("delete the petasos: block, leaving the plugins: block in place.")
    assert (f"First set PETASOS_{key.upper()} in Hermes's settings form" in last) is stops


def test_proceed_stores_through_the_writer_and_leaves_the_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--write --proceed calls Hermes's writer and tells the user how to remove the old section."""
    write_plugin(tmp_path)
    (tmp_path / "config.yaml").write_text(
        "petasos:\n  enabled: true\n  not_a_field: 1\n  profile_name: research\n",
        encoding="utf-8",
    )
    calls: list[dict[str, Any]] = []

    def remember(values: dict[str, Any], *, plugin_dir: Path) -> None:
        calls.append({"values": dict(values), "plugin_dir": plugin_dir})

    monkeypatch.setattr("petasos.hermes.migrate_cmd.write_settings", remember)
    code, out, _err = _run(
        ["config", "migrate", "--home", str(tmp_path), "--write", "--proceed"],
        capsys,
    )

    assert code == 0
    assert calls[0]["values"]["role"] == "research"
    assert calls[0]["plugin_dir"] == tmp_path / "plugins" / "petasos"
    assert "Hermes stored the new settings" in out
    assert "delete the petasos: block" in out
    assert "not_a_field" in (tmp_path / "config.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize("flags", [["--write"], ["--write", "--proceed"]])
def test_a_value_the_new_settings_refuse_stops_the_whole_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    """0.5 accepted any entity name. Leaving one out would look for less than was asked."""
    write_plugin(tmp_path)
    (tmp_path / "config.yaml").write_text(
        "petasos:\n  enabled: false\n  presidio_entities: [CREDIT_CARD, UK_NHS]\n",
        encoding="utf-8",
    )
    written: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "petasos.hermes.migrate_cmd.write_settings",
        lambda values, **_kwargs: written.append(values),
    )
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path), *flags], capsys)
    assert code == 2 and written == []
    assert '"UK_NHS" is not a known' in out
    assert "Nothing was written" in out and "Correct or remove that value" in out


def test_what_was_chosen_since_the_upgrade_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_plugin(tmp_path)
    (tmp_path / "config.yaml").write_text(
        "plugins:\n  entries:\n    petasos:\n      settings:\n        role: coding\n"
        "        overrides:\n          scanners:\n            timeout_seconds: 5.0\n"
        "petasos:\n  profile_name: research\n  fail_mode: closed\n"
        "  scanner_timeout_seconds: 20\n",
        encoding="utf-8",
    )
    written: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "petasos.hermes.migrate_cmd.write_settings",
        lambda values, **_kwargs: written.append(values),
    )
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path), "--write"], capsys)
    assert code == 0, out
    assert 'role stays "coding"' in out
    (stored,) = written
    assert "role" not in stored
    assert stored["overrides"]["fail_mode"] == "closed"
    assert stored["overrides"]["scanners"]["timeout_seconds"] == 5.0


def test_a_save_that_stops_half_way_has_not_paused_protection_and_says_what_it_did(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_plugin(tmp_path)
    config = tmp_path / "config.yaml"
    old = {"enabled": False, "profile_name": "research", "fail_mode": "closed"}
    config.write_text(json.dumps({"petasos": old}), encoding="utf-8")
    command = ["config", "migrate", "--home", str(tmp_path), "--write"]

    def save(values: dict[str, Any], *, plugin_dir: Path) -> None:
        kept: dict[str, Any] = {}
        for key, value in values.items():
            if key == "role":
                raise PermissionError("The disk is full.")
            kept[key] = value
            settings = {"entries": {"petasos": {"settings": kept}}}
            config.write_text(json.dumps({"plugins": settings, "petasos": old}), encoding="utf-8")

    monkeypatch.setattr("petasos.hermes.migrate_cmd.write_settings", save)
    code, out, _err = _run(command, capsys)
    assert code == 2
    assert "Hermes stored overrides and level, then stopped." in out
    assert "Not stored: role and enabled. The disk is full." in out

    # An administrator's key is found before anything is saved.
    config.write_text(json.dumps({"petasos": old}), encoding="utf-8")
    before = config.read_text(encoding="utf-8")
    fixed = frozenset({"plugins.entries.petasos.settings.role"})
    monkeypatch.setattr("petasos.hermes.migrate_cmd.managed_keys", lambda: fixed)
    code, out, _err = _run(command, capsys)
    assert code == 2 and "An administrator fixed role" in out
    assert config.read_text(encoding="utf-8") == before


def test_write_refuses_to_store_required_semgrep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An old semgrep_enabled true would become Required, so --write stores nothing."""
    write_plugin(tmp_path)
    original = "petasos:\n  enabled: true\n  semgrep_enabled: true\n"
    (tmp_path / "config.yaml").write_text(original, encoding="utf-8")
    calls: list[dict[str, Any]] = []

    def remember(values: dict[str, Any], *, plugin_dir: Path) -> None:
        calls.append(dict(values))

    monkeypatch.setattr("petasos.hermes.migrate_cmd.write_settings", remember)
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path), "--write"], capsys)

    assert code == 2
    assert calls == []
    assert "turns Semgrep on" in out
    assert "Nothing was written" in out
    assert "Set semgrep_enabled to false" in out
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == original


def test_clean_write_without_hermes_does_not_edit_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A clean migration still refuses to write the config itself when Hermes is absent."""
    write_plugin(tmp_path)
    original = "petasos:\n  enabled: true\n  profile_name: general\n"
    (tmp_path / "config.yaml").write_text(original, encoding="utf-8")
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path), "--write"], capsys)

    assert code == 2
    assert "does not edit the config file itself" in out
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == original


def test_missing_plugin_tells_the_user_to_install_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Storing settings needs the plugin directory Hermes reads the description from."""
    (tmp_path / "config.yaml").write_text(
        "petasos:\n  enabled: true\n",
        encoding="utf-8",
    )
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path), "--write"], capsys)

    assert code == 2
    assert "petasos hermes install" in out
    assert "petasos:" in (tmp_path / "config.yaml").read_text(encoding="utf-8")


def test_no_section_is_a_quiet_success(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A profile with no old section has nothing to convert."""
    (tmp_path / "config.yaml").write_text("plugins:\n  enabled: []\n", encoding="utf-8")
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path)], capsys)

    assert code == 0
    assert "No old petasos: section" in out


def test_yaml_reader_missing_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a YAML reader the command says so and does not pretend the section was empty."""
    (tmp_path / "config.yaml").write_text("petasos:\n  enabled: true\n", encoding="utf-8")
    monkeypatch.setattr("petasos.hermes.host.load_module", lambda _name: None)
    code, out, _err = _run(["config", "migrate", "--home", str(tmp_path)], capsys)

    assert code == 2
    assert "no YAML reader" in out


def test_usage_without_a_command_is_rejected(capsys: pytest.CaptureFixture[str]) -> None:
    """The bare command, and a group with no action, explain what to type."""
    assert main([]) == 2
    assert "doctor" in capsys.readouterr().err
    assert main(["hermes"]) == 2
    assert "hermes install" in capsys.readouterr().err
    assert main(["config"]) == 2
    assert "config set" in capsys.readouterr().err
