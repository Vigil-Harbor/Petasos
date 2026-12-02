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
