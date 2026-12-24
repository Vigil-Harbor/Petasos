"""What the enforcer writes down when settings are refused or a check fails."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import (
    Allow,
    Block,
    Enforcer,
    HostInfo,
    ManualClock,
    SettingsSnapshot,
    ToolCall,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

_CALL = ToolCall("write_file", {"content": "hello"}, session="s")


class _Events:
    def __init__(self) -> None:
        self.rows: list[Mapping[str, Any]] = []
        self.accepting = True

    def emit(self, event: Mapping[str, object]) -> bool:
        if self.accepting:
            self.rows.append(event)
        return self.accepting

    def of(self, kind: str) -> list[Mapping[str, Any]]:
        return [row for row in self.rows if row["event_type"] == kind]


class _Settings:
    def __init__(self) -> None:
        self.token = 0
        self.good()

    def good(self, config: PetasosConfig | None = None) -> None:
        self.token += 1
        self.now = SettingsSnapshot(
            armed=True, config=config or PetasosConfig(), secrets=Secrets(), token=self.token
        )

    def bad(self, error: str) -> None:
        self.token += 1
        self.now = SettingsSnapshot(
            armed=True, config=None, secrets=Secrets(), token=self.token, error=error
        )

    def __call__(self) -> SettingsSnapshot:
        return self.now


@pytest.fixture
def events() -> _Events:
    return _Events()


@pytest.fixture
def settings() -> _Settings:
    return _Settings()


@pytest.fixture
def enforcer(events: _Events, settings: _Settings) -> Iterator[Enforcer]:
    built = Enforcer(
        settings,
        host=HostInfo(redactor=lambda text, **_options: text),
        clock=ManualClock(monotonic=1_000.0),
        events=events,
    )
    built.start()
    assert built.settle(10)
    try:
        yield built
    finally:
        built.close()


def test_refused_settings_are_recorded_once_per_failure(
    enforcer: Enforcer, events: _Events, settings: _Settings
) -> None:
    settings.bad("level: unknown value")
    for _ in range(3):
        assert isinstance(enforcer.tool_call(_CALL), Allow)
    (first,) = events.of("settings_rejected")
    assert "level: unknown value" in first["reason"]

    settings.bad("role: unknown value")
    enforcer.tool_call(_CALL)
    assert len(events.of("settings_rejected")) == 2

    # The same mistake made again after a good save is a new event.
    settings.good()
    enforcer.tool_call(_CALL)
    settings.bad("role: unknown value")
    enforcer.tool_call(_CALL)
    assert len(events.of("settings_rejected")) == 3


def test_a_refusal_the_sink_could_not_take_is_tried_again(
    enforcer: Enforcer, events: _Events, settings: _Settings
) -> None:
    settings.bad("level: unknown value")
    events.accepting = False
    enforcer.tool_call(_CALL)
    events.accepting = True
    enforcer.tool_call(_CALL)
    assert len(events.of("settings_rejected")) == 1


@pytest.mark.parametrize(
    ("mode", "decision", "kind"),
    [("open", Allow, "passed_unchecked"), ("degraded", Block, "quarantine")],
)
def test_an_internal_failure_is_recorded_whatever_the_answer(
    enforcer: Enforcer,
    events: _Events,
    settings: _Settings,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    decision: type,
    kind: str,
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode=mode))  # type: ignore[arg-type]
    assert isinstance(enforcer.tool_call(_CALL), Allow)

    def broken(*_args: object) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr("petasos.enforce.enforcer.decide", broken)
    assert isinstance(enforcer.tool_call(_CALL), decision)
    (row,) = events.of(kind)
    assert row["tool"] == "write_file"
    assert row["session_id"] == "s"
    assert row["param_scan_degraded"] is True
