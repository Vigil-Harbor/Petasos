"""Real Hermes: Petasos refuses a question that Hermes would answer by itself."""

from __future__ import annotations

from pathlib import Path

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "unattended_harness.py"


def test_only_a_person_answers_petasos(installed: Sandbox) -> None:
    report = call(installed, {}, harness=_HARNESS, timeout=180)
    turns = report["turns"]
    for name, turn in turns.items():
        print(name, turn)
    for name, turn in turns.items():
        assert not any(seen["let_through"] for seen in turn.values()), (name, turn)
        guardrail = turn["guardrail"]
        if name.startswith("chat"):
            assert [seen["questions"] for seen in turn.values()] == [1, 1], (name, turn)
            assert "held" in guardrail["recorded"], (name, turn)
            continue
        assert not any(seen["questions"] for seen in turn.values()), (name, turn)
        if name != "own_turn" or report["knows_own_turns"]:
            assert "unattended" in guardrail["recorded"], (name, turn)
            assert "nobody can be asked" in guardrail["answer"], (name, turn)
