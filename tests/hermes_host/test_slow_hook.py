"""Real Hermes: a slow check refuses the call, and a slow result hook is skipped."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_at_least, requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "slow_hook_harness.py"


@pytest.mark.parametrize(
    "kind", ["native", pytest.param("sdk", marks=requires_hermes_at_least((1, 1, 0)))]
)
def test_a_call_whose_hook_is_too_slow_does_not_run(installed: Sandbox, kind: str) -> None:
    report = call(installed, {"kind": kind}, harness=_HARNESS, timeout=300)
    print(report)
    assert report["error"] is None, report
    ran = {name for name, seen in report["calls"].items() if seen["ran"]}
    results = {name for name, seen in report["calls"].items() if seen["result_seen"]}
    # Every call in this process is refused for a minute, although the hook is quick again.
    # A hook that hangs is given up on after three calls, until one of them ends.
    after = {"after_a_minute", "hung_then_done"}
    checked = {"quick", "other_process"} | after
    # A tool whose result hook, or SDK observer, is too slow runs as if the hook were not there.
    observed = {"slow_observer"} if kind == "sdk" else set()
    assert ran == checked | observed | {"slow_result", "next_result"}, report
    assert results == checked | observed, report
    assert report["hung_workers"] == 3, report
    assert "timed out or is still running" in report["calls"]["slow"]["answer"], report
