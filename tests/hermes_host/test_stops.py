"""Real Hermes: a stopped conversation stays stopped after a restart, until a person lifts it."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path

import pytest

from tests.hermes_host.client import Sandbox, call, sandbox_env
from tests.hermes_host.marks import compacts_in_place, requires_hermes_sandbox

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
        assert (first["early"]["session"] == first["session"]) is compacts_in_place()

    # A new process, the same conversation, and nothing bad in this turn.
    again = call(installed, {"resume": first["session"], "write": "again"}, harness=_HARNESS)
    print("again", again)
    assert again["history"]
    assert not again["written"]
    assert "Session terminated" in again["told"]
    # The model reads this: no conversation, no folder.
    assert "`hermes petasos stops` in a terminal" in again["told"]
    assert first["session"] not in again["told"] and str(installed.home) not in again["told"]

    other = call(installed, {"write": "other"}, harness=_HARNESS)
    assert other["written"], other

    listed = _command(installed, "stops")
    (key,) = re.findall(r"^  (\S+)  stopped ", listed, re.M)
    assert key not in again["told"]
    assert _NOTE not in listed
    kept = (installed.home / "petasos-stops.jsonl").read_text(encoding="utf-8")
    assert _NOTE not in kept
    assert (first["session"] in kept) and (key != first["session"]) == (
        bool(compact) and not compacts_in_place()
    )

    # The guard asks when an agent lifts a stop, and nobody is there to answer.
    request = {"write": "tried", "command": f"hermes petasos stops lift {key}"}
    tried = call(installed, request, harness=_HARNESS)
    print("tried", tried)
    assert "requires approval" in tried["told"]
    assert key in _command(installed, "stops")

    _command(installed, "stops", "lift", key)
    lifted = call(installed, {"resume": first["session"], "write": "lifted"}, harness=_HARNESS)
    print("lifted", lifted)
    assert lifted["written"], lifted
    rows = [
        json.loads(line)
        for line in (installed.home / "petasos-enforcement.jsonl").read_text().splitlines()
    ]
    (row,) = [row for row in rows if row["event_type"] == "stop_lifted"]
    assert row["session_id"] == key and row["by"]

    # With the guard paused, the command itself refuses an agent. This comes last, because
    # the agent's shell does not know this test's wheel. The full path is there because the
    # plain name in that shell can lead to a launcher another test wrote.
    executable = shlex.quote((installed.root / "venv" / "bin" / "hermes").as_posix())
    lift = f"{executable} petasos stops lift {shlex.quote(key)}"
    before = (installed.home / "petasos-stops.jsonl").read_bytes()
    tried = call(installed, {**request, "command": lift, "paused": True}, harness=_HARNESS)
    print("tried while paused", tried)
    assert "Not lifted." in tried["told"]
    assert (installed.home / "petasos-stops.jsonl").read_bytes() == before
