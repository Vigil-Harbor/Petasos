"""A stopped kanban worker's next turn, with the ids Hermes gives it."""

from __future__ import annotations

from pathlib import Path

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "turns_harness.py"


def test_a_stop_lasts_into_a_workers_next_turn(installed: Sandbox) -> None:
    """The worker reads a file, is stopped in the same turn, and is still stopped in the next."""
    report = call(installed, {}, harness=_HARNESS)
    assert not report["left"], report
    reads = report["reads"]
    assert "NOTE-WAS-READ" in reads["before"], report
    assert "BLOCKED by Petasos" in reads["stopped"], report
    assert "BLOCKED by Petasos" in reads["next-turn"], report
    # Hermes gives each turn a new task id. Without that this test shows nothing.
    assert len({hook["task_id"] for hook in report["calls"]}) == 2, report
    assert len({hook["session_id"] for hook in report["calls"]}) == 1, report
