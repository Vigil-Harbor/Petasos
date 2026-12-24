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
