"""A live call waits once for a running scan; explicit refresh can wait longer."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Allow, Block, Enforcer, Limits, SettingsSnapshot, ToolCall


@pytest.mark.parametrize("mode", ["open", "degraded", "closed"])
@pytest.mark.parametrize("tool", ["read_file", "write_file"])
def test_stuck_scan_costs_a_live_call_one_wait_and_frees_other_callbacks(
    mode: str, tool: str
) -> None:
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
                # Other callbacks answer while the call waits for the scan.
                status = pool.submit(enforcer.status)
                result = pool.submit(enforcer.tool_result, ToolCall("terminal"), "")
                assert status.result(timeout=0.5).state == "ready"
                assert result.result(timeout=0.5) is None
                # One evaluation wait, not a settings wait followed by another.
                decision = call.result(timeout=2.5)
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


def test_live_call_waits_out_a_short_scan_instead_of_falling_back() -> None:
    snapshot = SettingsSnapshot(armed=True, config=PetasosConfig(), secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, registry=(), limits=Limits(eval_timeout_s=5.0))
    enforcer.start()
    assert enforcer.settle(5)
    assert enforcer._core.runtime.inspect.acquire(timeout=1)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            call = pool.submit(
                enforcer.tool_call, ToolCall("write_file", {"content": "hello"}, session="s")
            )
            try:
                with pytest.raises(TimeoutError):
                    call.result(timeout=0.2)
            finally:
                enforcer._core.runtime.inspect.release()
            assert isinstance(call.result(timeout=4), Allow)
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
