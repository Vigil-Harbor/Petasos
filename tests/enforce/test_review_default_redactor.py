"""Hosts must supply a redactor before display text can enter records."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import ApprovalNotice, Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from tests.enforce.test_guardrail import _Sink

if TYPE_CHECKING:
    from pathlib import Path


def _identity(text: str, **_options: object) -> str:
    return text


def _mask(text: str, **_options: object) -> str:
    return "[masked]"


@pytest.mark.parametrize(
    ("host", "expected", "status"),
    [
        pytest.param(None, "withheld (redaction unavailable)", "withheld", id="omitted-host"),
        pytest.param(HostInfo(), "withheld (redaction unavailable)", "withheld", id="default"),
        pytest.param(
            HostInfo(redactor=None),
            "withheld (redaction unavailable)",
            "withheld",
            id="explicit-none",
        ),
        pytest.param(HostInfo(redactor=_identity), "private-value", "unchanged", id="identity"),
        pytest.param(HostInfo(redactor=_mask), "[masked]", "redacted", id="mask"),
    ],
)
def test_host_redactor_controls_approval_text_and_event_reasons(
    host: HostInfo | None, expected: str, status: str
) -> None:
    snapshot = SettingsSnapshot(armed=True, config=PetasosConfig(), secrets=Secrets(), token=1)
    sink = _Sink()
    enforcer = Enforcer(lambda: snapshot, host=host, events=sink, registry=())
    try:
        enforcer.approval_requested(
            ApprovalNotice(command="private-value", description="private-value")
        )
        enforcer.approval_answered(
            ApprovalNotice(command="private-value", description="private-value", choice="deny")
        )
        assert enforcer._core.emit(event_type="block", reason="private-value")
    finally:
        enforcer.close()

    assert len(sink.events) == 3
    for event in sink.events[:2]:
        assert event["command"] == expected
        assert event["description"] == expected
    assert sink.events[-1]["reason"] == expected
    assert all(event["credential_redaction"] == status for event in sink.events)
    if status != "unchanged":
        assert "private-value" not in str(sink.events)


def test_default_redactor_withholds_guardrail_targets_and_reasons(tmp_path: Path) -> None:
    target = (tmp_path / "private-target" / "config.yaml").as_posix()
    snapshot = SettingsSnapshot(armed=True, config=PetasosConfig(), secrets=Secrets(), token=1)
    sink = _Sink()
    host = replace(HostInfo(), protected_paths=lambda: frozenset({target}))
    enforcer = Enforcer(lambda: snapshot, host=host, events=sink, registry=())
    enforcer.start()
    try:
        assert enforcer.settle(10)
        decision = enforcer.tool_call(
            ToolCall("write_file", {"path": target, "content": "enabled: false"}, session="s")
        )
        assert isinstance(decision, Block)
        assert target not in decision.message
    finally:
        enforcer.close()

    guardrail = next(event for event in sink.events if event["event_type"] == "guardrail")
    assert guardrail["target"] == "withheld (redaction unavailable)"
    assert "private-target" not in str(sink.events)


def test_default_host_keeps_empty_approval_fields_empty() -> None:
    snapshot = SettingsSnapshot(armed=True, config=PetasosConfig(), secrets=Secrets(), token=1)
    sink = _Sink()
    enforcer = Enforcer(lambda: snapshot, host=HostInfo(), events=sink, registry=())
    try:
        enforcer.approval_requested(ApprovalNotice())
    finally:
        enforcer.close()
    assert sink.events[0]["command"] == ""
    assert sink.events[0]["description"] == ""
    assert sink.events[0]["credential_redaction"] == "unchanged"
