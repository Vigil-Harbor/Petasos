"""Settings tokens and explicit limits preserve the configured policy."""

from __future__ import annotations

from dataclasses import replace

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Enforcer, InitGate, Limits, SettingsSnapshot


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
