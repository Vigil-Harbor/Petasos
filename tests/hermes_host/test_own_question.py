"""Only a yes to Petasos's own question lets a guardrail change through.

Hermes shows a person one plugin's question for each call, the first in line. When
that could be another plugin's, Petasos refuses the change instead of asking.
"""

from __future__ import annotations

import os
from pathlib import Path

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "own_question_harness.py"
_THEIRS = "the other plugin asks"


def test_beside_a_plugin_that_loads_first(installed: Sandbox) -> None:
    seen = call(installed, {"place": "before"}, harness=_HARNESS, timeout=180)
    print(seen)
    assert seen["loaded"] == ["a-asks", "petasos"]
    steps = seen["steps"]
    # What Petasos does not guard is asked about, and answered, as without Petasos.
    for name in ("only_the_other_asks", "both_ask_about_a_risky_call"):
        assert steps[name]["asked"][0] == _THEIRS, (name, steps[name])
        assert steps[name]["ran"], (name, steps[name])
    for name in ("change_and_the_other_is_silent", "change_and_the_other_asks", "upload"):
        step = steps[name]
        assert step["asked"] == [], (name, step)
        assert not step["ran"], (name, step)
        assert "The plugin 'a-asks' checks calls before Petasos" in step["result"], (name, step)
        assert "in their own terminal" in step["result"] or name == "upload", (name, step)
    assert seen["recorded"].count("not_shown") == 3, seen["recorded"]


def test_beside_a_plugin_that_loads_after(installed: Sandbox) -> None:
    seen = call(installed, {"place": "after"}, harness=_HARNESS, timeout=180)
    print(seen)
    assert seen["loaded"] == ["petasos", "z-asks"]
    steps = seen["steps"]
    if os.environ.get("PETASOS_HERMES_PLUGIN") == "petasos-sdk":
        # Hermes delivers every legacy question before an SDK decision, regardless of name.
        for name, step in steps.items():
            if name in {"only_the_other_asks", "both_ask_about_a_risky_call"}:
                assert step["ran"], (name, step)
                continue
            assert step["asked"] == [], (name, step)
            assert not step["ran"], (name, step)
            assert "The plugin 'z-asks' checks calls before Petasos" in step["result"], (
                name,
                step,
            )
        return
    for name in ("change_and_the_other_asks", "change_for_the_session", "another_kind"):
        (asked,) = steps[name]["asked"]
        assert asked.startswith("Petasos asks"), (name, steps[name])
        assert steps[name]["ran"] is (name != "another_kind"), (name, steps[name])
    # The yes for the session covers this kind, and did not cover the other one.
    assert steps["the_same_kind_again"]["asked"] == []
    assert steps["the_same_kind_again"]["ran"]
    assert "not_shown" not in seen["recorded"]


def test_beside_a_plugin_that_ships_with_hermes(installed: Sandbox) -> None:
    """``disk-cleanup`` never asks. Petasos cannot know that, and refuses."""
    on = call(installed, {"place": "shipped_on"}, harness=_HARNESS, timeout=180)
    off = call(installed, {"place": "shipped_off"}, harness=_HARNESS, timeout=180)
    print(on, off)
    assert on["loaded"] == ["disk-cleanup", "petasos"]
    assert off["loaded"] == ["petasos"]
    for seen in (on, off):
        assert seen["steps"]["ordinary"]["ran"], seen
        assert seen["steps"]["ordinary"]["asked"] == [], seen
    refused = on["steps"]["change"]
    assert refused["asked"] == []
    assert not refused["ran"]
    assert "The plugin 'disk-cleanup' checks calls before Petasos" in refused["result"]
    assert "The person can run the command in their own terminal" in refused["result"]
    (asked,) = off["steps"]["change"]["asked"]
    assert asked.startswith("Petasos asks")
    assert off["steps"]["change"]["ran"]
