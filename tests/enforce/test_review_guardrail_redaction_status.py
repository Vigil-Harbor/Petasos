"""A guardrail record says what redaction did to the target it shows."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.config.secrets import Secrets
from petasos.enforce import Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.decisions import Approve
from tests.enforce.test_guardrail import _config, _Sink

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _identity(text: str, **_options: object) -> str:
    return text


def _mask(text: str, **_options: object) -> str:
    return "[masked]"


@pytest.mark.parametrize(
    ("redactor", "status"),
    [(None, "withheld"), (_identity, "unchanged"), (_mask, "redacted")],
)
def test_guardrail_record_reports_the_target_redaction(
    tmp_path: Path, redactor: Callable[..., str] | None, status: str
) -> None:
    protected = str(tmp_path / "config.yaml")
    sink = _Sink()
    snapshot = SettingsSnapshot(
        armed=True, config=_config(self_change="approve"), secrets=Secrets(), token=1
    )
    enforcer = Enforcer(
        lambda: snapshot,
        host=HostInfo(
            approve_directive=True,
            protected_paths=lambda: frozenset({protected}),
            redactor=redactor,
        ),
        events=sink,
        registry=(),
    )
    enforcer.start()
    assert enforcer.settle(10)
    try:
        decision = enforcer.tool_call(
            ToolCall(tool="write_file", args={"path": protected, "content": "x"}, session="s")
        )
        assert isinstance(decision, Approve)
        held = next(
            event
            for event in sink.events
            if event.get("event_type") == "guardrail" and event.get("decision") == "held"
        )
        assert held["credential_redaction"] == status
        shown = str(held["target"])
        if status == "unchanged":
            # The path itself, clipped to the display length and in the guard's
            # own form, so only what it is not can be asserted on every platform.
            assert shown
            assert shown != "withheld (redaction unavailable)"
            assert shown != "[masked]"
        else:
            assert "config.yaml" not in shown
    finally:
        enforcer.close()
