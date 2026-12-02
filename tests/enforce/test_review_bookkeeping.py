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


def test_confirmed_degraded_sessions_evict_the_oldest_approval() -> None:
    import logging

    from petasos.enforce.book import _MAX_DEGRADED, Book

    book = Book(ManualClock(), 30, logging.getLogger("petasos.test.retention"))
    for index in range(_MAX_DEGRADED + 1):
        session = f"session-{index}"
        key = (session, "turn", "call")
        book.note_degraded_pending(session, key)
        book.apply_degraded(key, True)
    assert not book.degraded_recorded("session-0")
    assert book.degraded_recorded(f"session-{_MAX_DEGRADED}")
    key = ("session-0", "next-turn", "call")
    book.note_degraded_pending("session-0", key)
    book.apply_degraded(key, True)
    assert book.degraded_recorded("session-0")
    assert not book.degraded_recorded("session-1")
