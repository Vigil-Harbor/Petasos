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
        guardrail = turn["guardrail"]
        if name.startswith("chat"):
            assert [seen["questions"] for seen in turn.values()] == [1, 1, 1], (name, turn)
            assert "held" in guardrail["recorded"], (name, turn)
            assert guardrail["let_through"] is name.startswith("chat_yes"), (name, turn)
            continue
        if name.endswith(tuple(report["unmarked"])):
            # Hermes says a person is there, so an earlier yes for the session still counts.
            assert guardrail["let_through"] is name.startswith("yes"), (name, turn)
            assert not turn["dangerous"]["let_through"], (name, turn)
            assert not turn["upload"]["let_through"], (name, turn)
            continue
        assert not any(seen["questions"] for seen in turn.values()), (name, turn)
        assert not any(seen["let_through"] for seen in turn.values()), (name, turn)
        for seen in turn.values():
            assert "unattended" in seen["recorded"], (name, turn)
        said = "nobody is present now" if name.startswith("yes") else "nobody can be asked"
        assert said in guardrail["answer"], (name, turn)
        for label in ("dangerous", "upload"):
            assert "nobody can be asked" in turn[label]["answer"], (name, turn)
