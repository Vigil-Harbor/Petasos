"""Guardrail records carry what a reader needs to tie an attempt to its decision."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from petasos.enforce import Allow, ApprovalNotice
from petasos.enforce.decisions import Approve
from tests.enforce.test_guardrail import _enforcer, _Sink, _write

if TYPE_CHECKING:
    from pathlib import Path


def _guardrail(sink: _Sink, decision: str) -> dict[str, object]:
    return next(
        event
        for event in reversed(sink.events)
        if event.get("event_type") == "guardrail" and event.get("decision") == decision
    )


def test_attempt_and_decision_carry_the_calls_ids(tmp_path: Path) -> None:
    sink = _Sink()
    enforcer, _source, path = _enforcer(tmp_path, sink)
    try:
        call = replace(_write(path), tool_call_id="call-1", turn_id="turn-1")
        decision = enforcer.tool_call(call)
        assert isinstance(decision, Approve)
        attempt = next(e for e in sink.events if e.get("event_type") == "selfmod_attempt")
        held = _guardrail(sink, "held")
        for event in (attempt, held):
            assert event["tool_call_id"] == "call-1"
            assert event["turn_id"] == "turn-1"

        enforcer.approval_answered(
            ApprovalNotice(pattern_key="plugin_rule:" + decision.rule_key, choice="session")
        )
        second = replace(_write(path), tool_call_id="call-2", turn_id="turn-2")
        assert isinstance(enforcer.tool_call(second), Allow)
        covered = _guardrail(sink, "covered")
        assert covered["tool_call_id"] == "call-2"
        assert covered["turn_id"] == "turn-2"
    finally:
        enforcer.close()


def test_a_call_without_ids_writes_none(tmp_path: Path) -> None:
    sink = _Sink()
    enforcer, _source, path = _enforcer(tmp_path, sink)
    try:
        assert isinstance(enforcer.tool_call(_write(path)), Approve)
        for event in sink.events:
            assert "tool_call_id" not in event
            assert "turn_id" not in event
    finally:
        enforcer.close()


@pytest.mark.parametrize(
    ("choice", "recorded"), [("session", "session"), ("once", "once"), ("deny", "denied")]
)
def test_an_answer_names_the_ask_it_answers(tmp_path: Path, choice: str, recorded: str) -> None:
    sink = _Sink()
    enforcer, _source, path = _enforcer(tmp_path, sink)
    try:
        decision = enforcer.tool_call(_write(path))
        assert isinstance(decision, Approve)
        held = _guardrail(sink, "held")
        enforcer.approval_answered(
            ApprovalNotice(pattern_key="plugin_rule:" + decision.rule_key, choice=choice)
        )
        answer = _guardrail(sink, recorded)
        assert answer["rule_id"] == held["rule_id"] == decision.rule_key
    finally:
        enforcer.close()
