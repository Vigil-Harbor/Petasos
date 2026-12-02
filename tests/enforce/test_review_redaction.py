"""Display redaction remains effective in guardrail prompts and records."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from petasos.enforce.decisions import Approve
from tests.enforce.test_guardrail import _enforcer, _Sink, _write

if TYPE_CHECKING:
    from pathlib import Path


def test_empty_redaction_does_not_restore_the_guardrail_target(tmp_path: Path) -> None:
    sink = _Sink()
    enforcer, _source, path = _enforcer(tmp_path, sink)
    enforcer._core.host = replace(enforcer._core.host, redactor=lambda text, **kwargs: "")
    try:
        decision = enforcer.tool_call(_write(path))
        assert isinstance(decision, Approve)
        assert path not in decision.message
        held = next(event for event in sink.events if event.get("decision") == "held")
        assert held["target"] == ""
    finally:
        enforcer.close()


def test_approval_tool_is_derived_from_the_redacted_command() -> None:
    from petasos.enforce.approvals import approval_event

    event = approval_event(
        "request",
        choice=None,
        armed=True,
        command="withheld (redaction unavailable)",
        description="",
        redaction="withheld",
        fields={"command": "<private-target> (plugin approval rule)"},
    )
    assert event["tool"] == ""
    visible = approval_event(
        "request",
        choice=None,
        armed=True,
        command="<write_file> (plugin approval rule)",
        description="",
        redaction="unchanged",
        fields={},
    )
    assert visible["tool"] == "write_file"
