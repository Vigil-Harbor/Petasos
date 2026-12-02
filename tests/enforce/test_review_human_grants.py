"""Only a person's answer may consume a guardrail ask."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from petasos.enforce import Allow, ApprovalNotice
from petasos.enforce.decisions import Approve
from tests.enforce.test_guardrail import _enforcer, _Sink, _write

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("choice", ["session", "always", "once", "deny"])
def test_nonhuman_answer_keeps_the_ask_open_for_a_person(tmp_path: Path, choice: str) -> None:
    enforcer, _source, path = _enforcer(tmp_path, _Sink())
    try:
        decision = enforcer.tool_call(_write(path))
        assert isinstance(decision, Approve)
        notice = ApprovalNotice(
            pattern_key="plugin_rule:" + decision.rule_key,
            choice=choice,
            decided_by="aux_llm",
        )
        enforcer.approval_answered(notice)
        assert not enforcer._core.grants.live("s1", enforcer._core.clock.monotonic())
        enforcer.approval_answered(replace(notice, decided_by="human", choice="session"))
        assert isinstance(enforcer.tool_call(_write(path)), Allow)
    finally:
        enforcer.close()
