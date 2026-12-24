"""The plugin directory for Hermes's plugin SDK, on a real Hermes 1.1 or later.

``PETASOS_HERMES_PLUGIN=petasos-sdk`` runs the other tests that take the
``installed`` fixture against this directory as well.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.hermes_host.client import PETASOS_HARNESS, Sandbox, call, fresh_home
from tests.hermes_host.marks import requires_hermes_at_least, requires_hermes_sandbox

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


def test_commands_tirith_checks_are_left_to_it(sdk: Sandbox) -> None:
    """Hermes shows one question for a call, so Petasos must not ask in front of Tirith."""
    facts = call(sdk, {"action": "tirith"}, harness=_HARNESS.with_name("tirith_harness.py"))
    assert facts["checker"] == "Tirith", facts
    assert [event["deferred_to"] for event in facts["deferred_events"]] == ["Tirith"], facts
    # Two plugins' warnings on one result are both kept, where the older entry keeps the first.
    assert facts["both"].startswith("[Petasos]")
    assert "[stand-in Tirith warning]" in facts["both"]


def test_turning_petasos_on_works_after_hermes_reloaded_its_plugins(sdk: Sandbox) -> None:
    """Hermes ends the plugin's settings service at a reload. Petasos must read the new one."""
    seen = call(sdk, {"action": "unpaused_after_a_reload"}, harness=_HARNESS, timeout=180)
    assert seen["other"] is True
    assert seen["paused"] is None and seen["reloaded"] is None, seen
    assert seen["set"][0] == 0, seen
    assert seen["on"], seen


def test_petasos_beside_a_loaded_tirith(sdk: Sandbox) -> None:
    """Hermes shows Tirith's hooks the call and the result before an SDK plugin's."""
    seen = call(sdk, {"action": "beside_tirith"}, harness=_HARNESS, timeout=180)
    # A command Tirith allows runs without a question, as with the older entry.
    assert seen["allowed"] == [[], True], seen
    # Tirith's warning after the JSON does not hide a phrase split over two lines of it.
    assert seen["split"].startswith("[Petasos]"), seen
    # Hermes shows one question for a call, and takes Tirith's first.
    assert [prompt["description"] for prompt in seen["both_ask"]] == ["stand-in Tirith asks"], seen


def test_only_a_yes_to_petasos_lets_a_guardrail_change_through(sdk: Sandbox) -> None:
    """The older plugin's question is shown first, and a person says yes to every one."""
    harness = _HARNESS.with_name("own_question_harness.py")
    seen = call(sdk, {"place": "before"}, harness=harness, timeout=180)
    print(seen)
    steps = seen["steps"]
    for name in ("only_the_other_asks", "both_ask_about_a_risky_call"):
        assert steps[name]["asked"][0] == "the other plugin asks", (name, steps[name])
        assert steps[name]["ran"], (name, steps[name])
    # With the other plugin silent, Petasos's own question is shown, and the yes counts.
    (asked,) = steps["change_and_the_other_is_silent"]["asked"]
    assert asked.startswith("Petasos asks")
    assert steps["change_and_the_other_is_silent"]["ran"]
    for name in ("change_and_the_other_asks", "upload"):
        assert steps[name]["asked"] == ["the other plugin asks"], (name, steps[name])
        assert not steps[name]["ran"], (name, steps[name])
        assert "Petasos's own question" in steps[name]["result"], (name, steps[name])


@pytest.mark.parametrize("enabled", [True, False])
def test_a_missing_package_blocks_every_call_and_says_why(sdk: Sandbox, enabled: bool) -> None:
    """Hermes would otherwise run the agent unchecked. A paused Petasos stays paused."""
    order = {"action": "missing_package", "enabled": enabled}
    seen = call(sdk, order, harness=_HARNESS, timeout=180)
    assert seen["error"] is None, seen
    status, printed = seen["doctor"]
    report = json.loads(printed)
    assert (status, report["verdict"], report["exit_code"]) == (2, "not_protected", 2)
    assert "missing, too old or broken" in report["summary"]
    if enabled:
        assert "missing, too old or broken" in seen["block"]
        assert "#hermes-plugin/petasos-sdk --enable --yes-deps --force" in seen["block"]
    else:
        assert seen["block"] is None
