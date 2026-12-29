"""Real Hermes: Petasos knows a conversation by the same key after Hermes restarts."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "restart_harness.py"


@pytest.mark.parametrize("by", ["resume", "chat"])
@pytest.mark.parametrize("compact", ["", "in_place", "rotate"])
def test_a_conversation_keeps_its_key_across_a_restart(
    installed: Sandbox, by: str, compact: str
) -> None:
    chat = {"chat": "42"} if by == "chat" else {}
    first = call(installed, {**chat, "compact": compact}, harness=_HARNESS)
    print("first", first)
    assert len(first["keys"]) == (2 if compact else 1), first
    if compact:
        rotated = len(set(first["sessions"])) == 2
        if compact == "rotate" and not rotated:
            # Seen on Hermes v1.1.2, where ``compression.in_place: false`` only warns.
            pytest.skip("This Hermes compacts in place whatever the setting.")
        assert rotated == (compact == "rotate"), first
    # A person can pick the conversation by its first id or by its newest one.
    for session_id in dict.fromkeys(first["sessions"]):
        again = call(installed, chat or {"resume": session_id}, harness=_HARNESS)
        print("again", session_id, again)
        assert again["pid"] != first["pid"]
        assert again["history"], again
        assert set(again["keys"]) == set(first["keys"]), (first, again)
        assert len(set(again["keys"])) == 1, again
