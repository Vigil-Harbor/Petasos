"""First notices and retained session approvals have bounded lifetimes."""

from __future__ import annotations

import pytest

from petasos.enforce import ManualClock
from petasos.enforce.book import Cadence, KeyCadence


@pytest.mark.parametrize("start", [0.0, 3.0, 29.9])
def test_first_notice_is_due_even_with_a_small_clock(start: float) -> None:
    clock = ManualClock(monotonic=start)
    cadence = Cadence(clock, 30.0)
    keyed = KeyCadence(clock, 30.0, 10)
    assert cadence.due()
    assert keyed.due("session")
    assert not cadence.due()
    assert not keyed.due("session")
    assert keyed.due("other")
    clock.advance(30)
    assert cadence.due()
    assert keyed.due("session")
