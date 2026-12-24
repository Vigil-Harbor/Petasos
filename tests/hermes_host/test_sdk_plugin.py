"""The plugin directory for Hermes's plugin SDK, on a real Hermes 1.1 or later.

``PETASOS_HERMES_PLUGIN=petasos-sdk`` runs the other tests that take the
``installed`` fixture against this directory as well.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.hermes_host.client import PETASOS_HARNESS, Sandbox, call, fresh_home
from tests.hermes_host.marks import requires_hermes_at_least, requires_hermes_sandbox
from tests.hermes_host.test_environment import _run

pytestmark = [requires_hermes_sandbox, requires_hermes_at_least((1, 1, 0))]

_ROOT = Path(__file__).resolve().parents[2]
_HARNESS = Path(__file__).resolve().parent / "sdk_harness.py"


@pytest.fixture
def sdk(petasos_wheel: Path, request: pytest.FixtureRequest) -> Sandbox:
    """A fresh home with the SDK plugin directory enabled and the wheel in place."""
    box = Sandbox(petasos_wheel, fresh_home(petasos_wheel, request.node.name))
    order = {"action": "install_home", "worktree": str(_ROOT), "plugin": "petasos-sdk"}
    assert call(box, order, harness=PETASOS_HARNESS, timeout=180)["ok"]
    return box


def test_the_catalog_check_accepts_the_directory(sdk: Sandbox) -> None:
    """``hermes plugins validate --require-sdk`` passes."""
    order = {"action": "validate", "require_sdk": True}
    report = call(sdk, order, harness=PETASOS_HARNESS, timeout=180)
    checks = report["report"]["checks"]
    assert [check for check in checks if not check.get("ok")] == []
    assert report["ok"] is True
    # Rule 9 of the catalog is a warning, so the checks alone would not show it.
    assert "private core imports" not in str(report)


def test_it_blocks_allows_and_asks_like_the_older_entry(sdk: Sandbox) -> None:
    """Settings, blocks and questions work the same through the SDK."""
    seen = call(sdk, {"action": "behaviour"}, harness=PETASOS_HARNESS, timeout=180)
    for name in ("injected", "dangerous", "kept", "still"):
        assert seen[name]["block"], (name, seen)
    for name in ("clean", "disarmed"):
        assert seen[name]["block"] is None, (name, seen)
    assert seen["asked"]["block"], seen


def test_two_profiles_in_one_process_keep_their_own_settings(sdk: Sandbox) -> None:
    """Pausing Petasos in one profile leaves the other checked, also after a reload."""
    seen = call(sdk, {"action": "two_profiles"}, harness=_HARNESS, timeout=180)
    assert seen["loaded"] is True
    assert seen["paused"] is None, seen
    assert all(seen[name] for name in ("before", "after", "reloaded")), seen
    assert len(seen["homes"]) == 2, seen


@pytest.mark.parametrize("enabled", [True, False])
def test_a_missing_package_blocks_every_call_and_says_why(sdk: Sandbox, enabled: bool) -> None:
    """Hermes would otherwise run the agent unchecked. A paused Petasos stays paused."""
    order = {"action": "missing_package", "enabled": enabled}
    seen = call(sdk, order, harness=_HARNESS, timeout=180)
    assert seen["error"] is None, seen
    assert "petasos" in seen["commands"]
    if enabled:
        assert "missing, too old or broken" in seen["block"]
        assert "#hermes-plugin/petasos-sdk --enable --yes-deps --force" in seen["block"]
    else:
        assert seen["block"] is None


def test_the_plugin_doctor_repairs_the_profile_it_was_asked_about(
    sdk: Sandbox, tmp_path: Path
) -> None:
    """It loads a copy from a temporary home, whose name is not a profile's."""
    work = sdk.home / "profiles" / "work"
    shutil.copytree(sdk.home / "plugins" / "petasos", work / "plugins" / "petasos")
    shutil.copy(sdk.home / "config.yaml", work / "config.yaml")
    broken = tmp_path / "petasos"
    broken.mkdir()
    (broken / "__init__.py").write_text("raise ImportError('broken here')\n", encoding="utf-8")
    asked = ["env", f"PYTHONPATH={tmp_path}", "hermes", "-p", "work", "plugins", "doctor"]
    shown = _run(sdk.root, sdk.home, [*asked, "petasos"])
    assert shown.returncode == 0, shown.stdout + shown.stderr
    # Hermes's doctor only sees that the plugin loaded. The reason is in the log.
    said = (work / "logs" / "errors.log").read_text(encoding="utf-8")
    assert "broken here" in said, said
    assert "Run hermes -p work plugins install" in said, said
