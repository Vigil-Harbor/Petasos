"""A guardrail change shows Petasos's own question, also beside a plugin that asks too.

Hermes shows a person one plugin's question for each call, the first in line.
"""

from __future__ import annotations

from pathlib import Path

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "own_question_harness.py"


def test_petasos_asks_before_a_plugin_that_loaded_first(installed: Sandbox) -> None:
    seen = call(installed, {}, harness=_HARNESS, timeout=180)
    print(seen)
    assert seen["loaded"] == ["a-asks", "petasos"], seen
    steps = seen["steps"]
    assert set(steps) == {"alone", "both", "for_the_session", "after_that", "hermes_too"}, seen
    for name, step in steps.items():
        assert step["asked"][0].startswith("Petasos asks"), (name, step)
        # The other plugin's question is not shown at all, before or after.
        assert "the other plugin asks" not in step["asked"], (name, step)
    assert steps["alone"]["ran"] and steps["both"]["ran"], steps
    # Hermes's own check comes later and still asks.
    assert len(steps["hermes_too"]["asked"]) == 2, steps["hermes_too"]
    assert not steps["hermes_too"]["ran"], steps["hermes_too"]
