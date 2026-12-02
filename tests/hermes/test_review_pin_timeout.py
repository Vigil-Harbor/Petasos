"""Invalid profile timeouts cannot prevent inspecting or removing a pin."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from petasos.hermes.dashboard.scope import load_home
from petasos.hermes.dashboard.status import status
from petasos.hermes.doctor_pin import pin_report
from petasos.hermes.invocation import quote_path
from petasos.hermes.pin_cmd import change_pin
from petasos.hermes.pinning import normalize_timeout
from tests.hermes.test_pin import scope as scope
from tests.hermes.test_review_install_support import isolated_home as isolated_home


def test_oversized_profile_timeout_uses_host_default(
    scope: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(scope.home))
    assert change_pin(scope.home, write=True)[1] == 0
    scope.profile["plugins"]["hook_callback_timeout"] = 10**400
    (scope.home / "config.yaml").write_text(json.dumps(scope.profile))
    assert normalize_timeout(10**400) == 30
    checks, facts, _ = pin_report(scope.profile)
    assert facts["known"] is True and checks
    assert status(load_home(scope.home), home_label="temporary")["pin"]["known"] is True
    assert change_pin(scope.home, remove=True)[1] == 0


def test_pin_repair_advice_retains_selected_home(
    scope: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert change_pin(scope.home, write=True)[1] == 0
    document = scope.read()
    document["plugins"]["enabled"] = []
    (scope.directory / "config.yaml").write_text(json.dumps(document))
    checks, _, _ = pin_report(scope.profile, home=scope.home)
    disabled = next(check for check in checks if check.id == "pin_disabled")
    assert f"--home {quote_path(scope.home)}" in disabled.next_step
