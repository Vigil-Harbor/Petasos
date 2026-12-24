"""What Hermes runs after a stop, with the ids Hermes gives it."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "turns_harness.py"


def test_a_stop_lasts_into_a_workers_next_turn(installed: Sandbox) -> None:
    """The worker reads a file, is stopped in the same turn, and is still stopped in the next."""
    steps = ["before", "stopped", "end", "next-turn", "end"]
    report = call(installed, {"case": "kanban", "steps": steps}, harness=_HARNESS)
    assert not report["left"], report
    reads = report["reads"]
    assert "NOTE-WAS-READ" in reads["before"], report
    assert "BLOCKED by Petasos" in reads["stopped"], report
    assert "BLOCKED by Petasos" in reads["next-turn"], report
    # Hermes gives each turn a new task id. Without that this test shows nothing.
    assert len({hook["task_id"] for hook in report["calls"]}) == 2, report
    assert len({hook["session_id"] for hook in report["calls"]}) == 1, report


@pytest.mark.parametrize("stopped", [True, False])
def test_a_branch_inherits_a_stop_and_nothing_else(installed: Sandbox, stopped: bool) -> None:
    """A branch copies the text that caused the stop. Any other branch is clean."""
    steps = ["before", *(["stopped"] if stopped else []), "end", "branch", "end"]
    report = call(installed, {"case": "branch", "steps": steps}, harness=_HARNESS)
    assert not report["left"], report
    assert "NOTE-WAS-READ" in report["reads"]["before"], report
    expected = "BLOCKED by Petasos" if stopped else "NOTE-WAS-READ"
    assert expected in report["reads"]["branch"], report
    # Hermes gives a branch its own session and conversation. Without that this shows nothing.
    assert len({hook["session_id"] for hook in report["calls"]}) == 2, report
    assert len({hook["conversation_id"] for hook in report["calls"]}) == 2, report
