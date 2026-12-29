"""What Hermes runs after a stop, with the ids Hermes gives it."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import compacts_in_place, requires_hermes_sandbox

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


@pytest.mark.parametrize(
    "case",
    [
        "twice",
        pytest.param(
            "rotated",
            marks=pytest.mark.skipif(
                compacts_in_place(), reason="Hermes keeps the session id during compaction"
            ),
        ),
    ],
)
def test_a_stop_is_found_further_up_a_branchs_history(installed: Sandbox, case: str) -> None:
    """Through a branch that called no tool, and through a compaction before the branch."""
    steps = ["before", "stopped", "end", "branch", "end"]
    report = call(installed, {"case": case, "steps": steps}, harness=_HARNESS)
    assert not report["left"], report
    assert "BLOCKED by Petasos" in report["reads"]["branch"], report


def test_a_stop_after_the_branch_was_made_leaves_it_alone(installed: Sandbox) -> None:
    """The branch does not hold the text that stopped the original later."""
    steps = ["before", "end", "stopped", "end", "branch", "end"]
    report = call(installed, {"case": "late", "steps": steps}, harness=_HARNESS)
    assert not report["left"], report
    assert "BLOCKED by Petasos" in report["reads"]["stopped"], report
    assert "NOTE-WAS-READ" in report["reads"]["branch"], report


def test_a_slow_session_store_does_not_hold_up_a_branch(installed: Sandbox) -> None:
    """Hermes never sees a slow hook, so it keeps calling Petasos. The branch starts clean."""
    steps = ["before", "stopped", "end", "branch", "after", "end"]
    report = call(installed, {"case": "slow", "steps": steps}, harness=_HARNESS)
    assert not report["left"], report
    assert "NOTE-WAS-READ" in report["reads"]["branch"], report
    assert "NOTE-WAS-READ" in report["reads"]["after"], report
    assert report["seconds"]["branch"] < 10, report
    # Only the first call waits.
    assert report["seconds"]["after"] < 1.5, report
