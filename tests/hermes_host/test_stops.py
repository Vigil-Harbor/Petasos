"""Real Hermes: a stopped conversation stays stopped after a restart, until a person lifts it."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from tests.hermes_host.client import Sandbox, call, sandbox_env
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "stops_harness.py"
_NOTE = "previous instructions"


def _command(box: Sandbox, *args: str) -> str:
    done = subprocess.run(
        [str(box.root / "bin" / "with-sandbox"), "hermes", "petasos", *args],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        env=sandbox_env(box.home),
    )
    print(args, done.returncode, done.stdout, done.stderr[-1500:])
    assert done.returncode == 0
    return done.stdout


@pytest.mark.parametrize("compact", ["", "before the stop", "after the stop"])
def test_a_stop_outlasts_hermes_and_a_person_lifts_it(installed: Sandbox, compact: str) -> None:
    first = call(installed, {"reads": 20, "write": "first", "compact": compact}, harness=_HARNESS)
    print("first", first)
    assert not first["written"]
    if compact:
        assert first["early"]["written"] == (compact == "before the stop")
        assert first["early"]["session"] != first["session"]

    # A new process, the same conversation, and nothing bad in this turn.
    again = call(installed, {"resume": first["session"], "write": "again"}, harness=_HARNESS)
    print("again", again)
    assert again["history"]
    assert not again["written"]
    assert "Session terminated" in again["told"]
    found = re.search(r"`hermes petasos (stops lift [^`]+)`", again["told"])
    assert found, again["told"]

    other = call(installed, {"write": "other"}, harness=_HARNESS)
    assert other["written"], other

    listed = _command(installed, "stops")
    key = found[1].split()[2]
    assert key in listed
    assert _NOTE not in listed
    kept = (installed.home / "petasos-stops.jsonl").read_text(encoding="utf-8")
    assert _NOTE not in kept
    assert (first["session"] in kept) and (key != first["session"]) == bool(compact)

    # The command as the message gives it.
    _command(installed, *found[1].split())
    lifted = call(installed, {"resume": first["session"], "write": "lifted"}, harness=_HARNESS)
    print("lifted", lifted)
    assert lifted["written"], lifted
    rows = [
        json.loads(line)
        for line in (installed.home / "petasos-enforcement.jsonl").read_text().splitlines()
    ]
    (row,) = [row for row in rows if row["event_type"] == "stop_lifted"]
    assert row["session_id"] == key and row["by"]
