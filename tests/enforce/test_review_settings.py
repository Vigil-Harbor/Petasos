"""Settings tokens and explicit limits preserve the configured policy."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Allow, Enforcer, InitGate, Limits, SettingsSnapshot, ToolCall

if TYPE_CHECKING:
    import pytest


def test_evaluation_limits_preserve_the_configured_startup_wait() -> None:
    base = PetasosConfig()
    config = replace(base, startup=replace(base.startup, wait_seconds=9.0))
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    enforcer = Enforcer(
        lambda: snapshot,
        registry=(),
        limits=Limits(eval_timeout_s=5.0),
        init=InitGate.held(skip_wait=True),
    )
    try:
        enforcer.start()
        assert enforcer._core._budget() == 9.0
    finally:
        enforcer.close()


def test_applied_token_keeps_switch_observation_when_validation_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = SettingsSnapshot(armed=True, config=PetasosConfig(), secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, registry=())
    enforcer.start()
    assert enforcer.settle(5)

    def unavailable(*args: object, **kwargs: object) -> None:
        raise RuntimeError("validation unavailable")

    try:
        monkeypatch.setattr("petasos.enforce.core.validate_snapshot", unavailable)
        snapshot = replace(snapshot, armed=False)
        assert enforcer.status().state == "disarmed"
        snapshot = replace(snapshot, armed=True)
        assert enforcer.status().state == "ready"
    finally:
        enforcer.close()


def test_already_validated_pending_token_can_apply_without_revalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = PetasosConfig()
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, registry=())
    enforcer.start()
    assert enforcer.settle(5)

    def unavailable(*args: object, **kwargs: object) -> None:
        raise RuntimeError("validation unavailable")

    try:
        changed = replace(config, normalization=replace(config.normalization, nfkc=False))
        snapshot = replace(snapshot, config=changed, token=2)
        assert enforcer.status().state == "ready"
        monkeypatch.setattr("petasos.enforce.core.validate_snapshot", unavailable)
        assert isinstance(enforcer.tool_call(ToolCall("read_file", session="s")), Allow)
        assert enforcer._core.engine is not None
        assert enforcer._core.engine.config == changed
    finally:
        enforcer.close()
