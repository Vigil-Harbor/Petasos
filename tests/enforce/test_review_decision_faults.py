"""Bookkeeping faults preserve decisions and the terminated-session floor."""

from __future__ import annotations

from dataclasses import replace

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Allow, Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall


def _enforcer() -> Enforcer:
    snapshot = SettingsSnapshot(
        armed=True, config=replace(PetasosConfig(), fail_mode="open"), secrets=Secrets(), token=1
    )
    enforcer = Enforcer(lambda: snapshot, host=HostInfo(subagent_hooks=True), registry=())
    enforcer.start()
    assert enforcer.settle(5)
    return enforcer


def _broken(*args: object, **kwargs: object) -> None:
    raise RuntimeError("bookkeeping failed")


@pytest.mark.parametrize("terminated", [False, True])
def test_replay_bookkeeping_cannot_replace_a_decision(
    terminated: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    enforcer = _enforcer()
    call = ToolCall("write_file", {"content": "hello"}, session="s")
    try:
        if terminated:
            assert enforcer._core.engine is not None
            enforcer._core.engine.tracker.terminate_session("s")
        expected = enforcer.tool_call(call)
        monkeypatch.setattr(enforcer._core.replays, "finish", _broken)
        actual = enforcer.tool_call(replace(call, turn_id="turn", tool_call_id="call"))
        assert actual == expected
        if terminated:
            assert isinstance(actual, Block) and actual.message
    finally:
        enforcer.close()


@pytest.mark.parametrize("ancestor", [False, True])
def test_internal_failure_keeps_the_terminated_floor(
    ancestor: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    enforcer = _enforcer()
    try:
        engine = enforcer._core.engine
        assert engine is not None
        session = "s"
        if ancestor:
            assert engine.lineage is not None
            engine.lineage.register("child", session)
        engine.tracker.terminate_session(session)
        monkeypatch.setattr(enforcer._core, "observe", _broken)
        decision = enforcer.tool_call(
            ToolCall("read_file", session="child" if ancestor else session)
        )
        assert isinstance(decision, Block)
        assert "tier3" in decision.message
    finally:
        enforcer.close()


@pytest.mark.parametrize("call_fails", [False, True], ids=["guard", "after-a-failure"])
def test_an_unread_parent_blocks_and_says_so(
    call_fails: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    enforcer = _enforcer()
    try:
        engine = enforcer._core.engine
        assert engine is not None and engine.lineage is not None
        engine.lineage.register("child", "parent")
        real = engine.tracker.is_terminated

        def is_terminated(session: str) -> bool:
            if session == "parent":
                raise RuntimeError("unreadable")
            return real(session)

        call = ToolCall("read_file", {"path": "notes.txt"}, session="child")
        with monkeypatch.context() as broken:
            broken.setattr(engine.tracker, "is_terminated", is_terminated)
            if call_fails:
                broken.setattr(enforcer._core, "observe", _broken)
            decision = enforcer.tool_call(call)
            assert isinstance(decision, Block)
            assert "could not verify this conversation's risk state" in decision.message
            assert "threshold" not in decision.message and "tier3" not in decision.message
            # One that was stopped itself is still told so.
            engine.tracker.terminate_session("stopped")
            engine.lineage.register("stopped", "parent")
            stopped = enforcer.tool_call(replace(call, session="stopped"))
            assert isinstance(stopped, Block) and "tier3" in stopped.message
        assert isinstance(enforcer.tool_call(call), Allow)
    finally:
        enforcer.close()


def test_open_internal_failure_without_an_engine_still_allows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enforcer = _enforcer()
    try:
        enforcer._core.engine = None
        monkeypatch.setattr(enforcer._core, "observe", _broken)
        assert isinstance(enforcer.tool_call(ToolCall("read_file", session="s")), Allow)
    finally:
        enforcer.close()
