"""First notices and retained session approvals have bounded lifetimes."""

from __future__ import annotations

from typing import Any

import pytest

from petasos.config import from_mapping
from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import (
    Allow,
    ApprovalGrant,
    ApprovalNotice,
    Approve,
    Enforcer,
    HostInfo,
    ManualClock,
    SettingsSnapshot,
    ToolCall,
)
from petasos.enforce.book import Cadence, KeyCadence
from petasos.model import ScanResult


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


class _Broken:
    name = "broken"

    async def scan(self, text: str, **_options: Any) -> ScanResult:
        return ScanResult(self.name, (), 0.0, error="backend missing")


def _call(session: str, call_id: str = "call_0") -> ToolCall:
    return ToolCall(
        "terminal",
        {"command": "ls"},
        session=session,
        host_session="host",
        turn_id="turn",
        tool_call_id=call_id,
    )


def _answer(enforcer: Enforcer, call_id: str = "call_0") -> None:
    enforcer.approval_answered(
        ApprovalNotice(
            pattern_key="plugin_rule:petasos.degraded",
            session_id="host",
            turn_id="turn",
            tool_call_id=call_id,
            choice="session",
        )
    )


def test_an_answer_covers_only_the_conversation_that_asked() -> None:
    config = from_mapping(PetasosConfig, {"tools": {"dangerous_posture": "approve"}})
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    host = HostInfo(approve_directive=True, approval_grant=lambda: ApprovalGrant())
    enforcer = Enforcer(lambda: snapshot, host=host, registry=(), scanners=(_Broken(),))
    enforcer.start()
    assert enforcer.settle(10)
    try:
        # Two helpers of one turn whose model numbers its calls from zero.
        assert isinstance(enforcer.tool_call(_call("a")), Approve)
        assert isinstance(enforcer.tool_call(_call("b")), Approve)
        _answer(enforcer)
        assert isinstance(enforcer.tool_call(_call("c")), Approve)
        _answer(enforcer)
        for session in ("a", "b", "c"):
            assert isinstance(enforcer.tool_call(_call(session, "later")), Approve), session

        # Asked under an id of its own, the answer counts, for that one alone.
        assert isinstance(enforcer.tool_call(_call("a", "own")), Approve)
        _answer(enforcer, "own")
        assert isinstance(enforcer.tool_call(_call("a", "next")), Allow)
        assert isinstance(enforcer.tool_call(_call("b", "next")), Approve)
    finally:
        enforcer.close()
