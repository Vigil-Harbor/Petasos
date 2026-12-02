"""Host hooks and explicit startup share a single initialization."""

from __future__ import annotations

import threading

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Allow, Enforcer, InitGate, SettingsSnapshot, ToolCall


def _enforcer(gate: InitGate | None = None) -> Enforcer:
    snapshot = SettingsSnapshot(armed=True, config=PetasosConfig(), secrets=Secrets(), token=1)
    return Enforcer(lambda: snapshot, registry=(), init=gate)


@pytest.mark.parametrize("hook_first", [True, False])
def test_start_and_hook_keep_the_running_engine(hook_first: bool) -> None:
    enforcer = _enforcer()
    call = ToolCall("read_file", session="s")
    try:
        if hook_first:
            assert isinstance(enforcer.tool_call(call), Allow)
        else:
            enforcer.start()
            assert enforcer.settle(5)
        engine = enforcer._core.engine
        assert engine is not None
        enforcer.start()
        assert enforcer.settle(5)
        assert enforcer.status().state == "ready"
        assert isinstance(enforcer.tool_call(call), Allow)
        assert enforcer._core.engine is engine
    finally:
        enforcer.close()


def test_start_during_inline_build_does_not_finish_settle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = InitGate.held()
    entered = threading.Event()
    original = gate.wait

    def wait() -> str | None:
        entered.set()
        return original()

    monkeypatch.setattr(gate, "wait", wait)
    enforcer = _enforcer(gate)
    hook = threading.Thread(target=enforcer.tool_call, args=(ToolCall("read_file"),))
    hook.start()
    try:
        assert entered.wait(5)
        enforcer.start()
        assert not enforcer.settle(0.1)
        assert enforcer.status().state == "starting"
        gate.release()
        hook.join(5)
        assert not hook.is_alive()
        assert enforcer.settle(5)
        engine = enforcer._core.engine
        assert engine is not None
        assert enforcer.status().state == "ready"
        assert isinstance(enforcer.tool_call(ToolCall("read_file")), Allow)
        assert enforcer._core.engine is engine
    finally:
        gate.release()
        hook.join(5)
        enforcer.close()
