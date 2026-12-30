"""A stopped conversation's helpers, with the ids Hermes gives them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import compacts_in_place, requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "helper_harness.py"
_IN_PLACE = "The stop held, but this Hermes compacts in place, so no session changed."


@pytest.mark.parametrize("stop_parent", [False, True])
def test_a_helper_is_stopped_with_the_conversation_that_started_it(
    installed: Sandbox, stop_parent: bool
) -> None:
    """The helper and its own helper read a file, unless their parent is stopped."""
    report = call(installed, {"stop": "parent" if stop_parent else ""}, harness=_HARNESS)
    assert report["finished"], report
    reads: dict[str, str] = report["reads"]
    for agent in ("helper", "nested"):
        assert ("NOTE-WAS-READ" in reads[agent]) is not stop_parent, (agent, report)
    if stop_parent:
        assert reads["parent"], "the parent was never stopped, so this shows nothing"

    # Hermes runs a helper's tools under its subagent id, not its session id.
    starts: list[dict[str, Any]] = [h for h in report["hooks"] if h["hook"] == "subagent_start"]
    calls = {
        h["session_id"]: h["task_id"] for h in report["hooks"] if h["hook"] == "pre_tool_call"
    }
    assert len(starts) == 2, report
    for start in starts:
        assert calls[start["child_session_id"]] == start["child_subagent_id"]
        assert start["child_subagent_id"] != start["child_session_id"]
        assert start["parent_session_id"] in calls


def test_a_stop_after_a_compaction_reaches_a_running_helper(installed: Sandbox) -> None:
    """With ``compression.in_place: false`` the parent has a new session when it is stopped."""
    report = call(installed, {"stop": "parent", "rotate": True}, harness=_HARNESS)
    assert report["finished"], report
    for agent in ("parent", "nested", "helper"):
        assert "BLOCKED by Petasos" in report["reads"][agent], report
    if compacts_in_place() and report["next_session"] == report["parent_session"]:
        pytest.skip(_IN_PLACE)
    assert report["next_session"] != report["parent_session"], report


@pytest.mark.parametrize("stop", ["parent", ""])
def test_a_stop_outlasts_the_link_to_a_helper(installed: Sandbox, stop: str) -> None:
    """The helpers' next calls come after ``tools.lineage.edge_ttl_seconds`` has passed."""
    report = call(installed, {"stop": stop, "link_seconds": 4}, harness=_HARNESS)
    assert report["finished"], report
    expected = "BLOCKED by Petasos" if stop else "NOTE-WAS-READ"
    for agent in ("nested", "helper"):
        assert expected in report["reads"][agent], (agent, report)


def test_a_stopped_helper_that_compacts_stays_stopped(installed: Sandbox) -> None:
    """Its next call has a new session and its parent's conversation, which is not stopped."""
    report = call(installed, {"stop": "helper", "rotate": True}, harness=_HARNESS)
    assert report["finished"], report
    assert "BLOCKED by Petasos" in report["reads"]["helper"], report
    assert not report["reads"]["parent"], report
    if compacts_in_place() and report["sessions"]["next_helper"] == report["sessions"]["helper"]:
        pytest.skip(_IN_PLACE)
    assert report["sessions"]["next_helper"] != report["sessions"]["helper"], report
