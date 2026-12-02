"""Failed first fires release their reservation; absent host ids agree."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from petasos.enforce import Allow, ApprovalNotice, Block, ManualClock
from petasos.enforce.decisions import Approve
from petasos.enforce.replays import Replays
from tests.enforce.test_guardrail import _enforcer, _Sink, _write
from tests.enforce.test_replays import _call, _notice

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("host_session", [None, "", "host"])
def test_human_answer_matches_an_absent_or_present_host_session(host_session: str | None) -> None:
    replay = Replays(ManualClock())
    key = replay.key(replace(_call(), host_session=host_session), "task")
    replay.remember(key, Approve("ask", "rule"))
    notice = _notice(session_id=host_session or "")
    replay.request(replace(notice, choice=None))
    replay.answer(notice)
    assert replay.allowed(key)
    assert not replay.allowed(replay.key(replace(_call(), host_session="other"), "task"))


def test_retry_after_a_failed_decision_can_reuse_human_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    enforcer, _source, path = _enforcer(tmp_path, _Sink())
    call = replace(_write(path), host_session="host", turn_id="turn", tool_call_id="call")

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("observation failed")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(enforcer._core, "observe", broken)
            assert isinstance(enforcer.tool_call(call), Block)
        decision = enforcer.tool_call(call)
        assert isinstance(decision, Approve)
        notice = ApprovalNotice(
            pattern_key="plugin_rule:" + decision.rule_key,
            session_id="host",
            turn_id="turn",
            tool_call_id="call",
            choice="once",
            decided_by="human",
        )
        enforcer.approval_requested(replace(notice, choice=None))
        enforcer.approval_answered(notice)
        assert isinstance(enforcer.tool_call(call), Allow)
    finally:
        enforcer.close()


def test_cleanup_preserves_completed_and_replacement_reservations() -> None:
    clock = ManualClock()
    replay = Replays(clock)
    key = replay.key(_call(), "task")
    first = replay.reserve(key)
    replay.finish(key, first, Block("stopped"))
    replay.cancel(key, first)
    assert replay.reserve(key) is None
    clock.advance(301)
    replacement = replay.reserve(key)
    assert replacement is not None
    replay.cancel(key, first)
    replay.finish(key, replacement, Allow())
    assert replay.allowed(key)
