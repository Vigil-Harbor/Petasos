"""Live calls fail promptly on contention; explicit refresh can wait."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Allow, Block, Enforcer, Limits, SettingsSnapshot, ToolCall


@pytest.mark.parametrize("mode", ["open", "degraded", "closed"])
@pytest.mark.parametrize("tool", ["read_file", "write_file"])
def test_busy_live_call_returns_promptly_under_failure_policy(mode: str, tool: str) -> None:
    config = replace(PetasosConfig(), fail_mode=mode)  # type: ignore[arg-type]
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, registry=(), limits=Limits(eval_timeout_s=1.5))
    enforcer.start()
    assert enforcer.settle(5)
    engine = enforcer._core.engine
    assert engine is not None
    changed = replace(config, normalization=replace(config.normalization, nfkc=False))
    snapshot = replace(snapshot, config=changed, token=2)
    assert enforcer._core.runtime.inspect.acquire(timeout=1)
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            call = pool.submit(
                enforcer.tool_call, ToolCall(tool, {"content": "hello"}, session="s")
            )
            try:
                decision = call.result(timeout=0.5)
                status = pool.submit(enforcer.status)
                result = pool.submit(enforcer.tool_result, ToolCall("terminal"), "")
                assert status.result(timeout=0.5).state == "ready"
                assert result.result(timeout=0.5) is None
                if tool == "read_file":
                    assert isinstance(decision, Allow)
                else:
                    assert isinstance(decision, Block)
                    assert decision.message
                assert engine.config == config
            finally:
                enforcer._core.runtime.inspect.release()
        assert isinstance(enforcer.tool_call(ToolCall("read_file", session="s")), Allow)
        assert engine.config == changed
    finally:
        enforcer.close()


def test_explicit_refresh_waits_for_inspection_to_finish() -> None:
    config = PetasosConfig()
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, registry=(), limits=Limits(eval_timeout_s=1.5))
    enforcer.start()
    assert enforcer.settle(5)
    snapshot = replace(snapshot, config=replace(config, fail_mode="closed"), token=2)
    assert enforcer._core.runtime.inspect.acquire(timeout=1)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            refresh = pool.submit(enforcer.refresh)
            try:
                with pytest.raises(TimeoutError):
                    refresh.result(timeout=0.1)
            finally:
                enforcer._core.runtime.inspect.release()
            refresh.result(timeout=1)
        assert enforcer._core.engine is not None
        assert enforcer._core.engine.config.fail_mode == "closed"
    finally:
        enforcer.close()
