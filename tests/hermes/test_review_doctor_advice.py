"""Doctor advice reflects the profile state and the enforcer's decisions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.hermes.doctor import examine
from tests.hermes.conftest import healthy_home, write_config

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("problem", ["broken", "no-reader"])
def test_unreadable_config_requires_read_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    if problem == "broken":
        write_config(home, "plugins: [broken")
    else:
        monkeypatch.setattr("petasos.hermes.doctor_report.read_config", lambda _: (None, problem))
    report = examine(home, home_reason="test")
    assert report.exit_code == 2
    enabled = next(c for c in report.checks if c.id == "plugin_enabled")
    settings = next(c for c in report.checks if c.id == "settings")
    assert enabled.next_step == settings.next_step
    for check in report.checks:
        if check.id in {"plugin_enabled", "hermes_environment", "dashboard"}:
            assert "not turned on" not in check.summary
            assert "could not" in check.summary
            assert "plugins enable" not in check.next_step


@pytest.mark.parametrize("scanner", ["prompt_guard", "presidio"])
def test_disabled_scanner_advice_turns_it_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scanner: str
) -> None:
    from petasos.config.layers import resolve
    from petasos.hermes.doctor_advice import scanner_report

    healthy_home(tmp_path, monkeypatch)
    resolved = resolve(
        {"role": "support", "overrides": {"scanners": {scanner: {"enabled": "off"}}}}
    )
    _, suggestions, rows = scanner_report(resolved)
    assert next(row for row in rows if row["id"] == scanner)["state"] == "off"
    assert any(f"config set scanners.{scanner}.enabled auto" in line for line in suggestions)
    assert not any(f"scanner add {scanner}" in line for line in suggestions)


def test_unresolved_settings_leave_guardrail_mode_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.hermes.conftest import enabled_config

    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role="support", level="invalid"))
    report = examine(home, home_reason="test")
    guardrail = next(c for c in report.checks if c.id == "guardrail")
    assert "unknown" in guardrail.summary.lower()
    assert "30 minutes" not in guardrail.meaning


def test_missing_disabled_plugin_advises_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    healthy_home(tmp_path, monkeypatch)
    from petasos.hermes.doctor_install import enabled_check

    check = enabled_check({"plugins": {"disabled": ["petasos"]}}, tmp_path, files_in_place=False)
    assert "hermes install" in check.next_step
    assert "plugins enable" not in check.next_step


def test_scanner_construction_failure_points_to_visible_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.config.layers import resolve
    from petasos.hermes.doctor_advice import scanner_report

    healthy_home(tmp_path, monkeypatch)

    def broken(*args: object, **kwargs: object) -> object:
        raise RuntimeError("scanner registration failed")

    monkeypatch.setattr("petasos.hermes.doctor_advice.compose", broken)
    checks, _, rows = scanner_report(resolve({}))
    assert checks[0].meaning == "scanner registration failed"
    assert "log" not in str(rows[1]["fix"])
    assert "scanners check" in str(rows[1]["fix"])
