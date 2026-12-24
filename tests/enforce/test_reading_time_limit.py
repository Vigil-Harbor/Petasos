"""A call whose reading never ends gets its answer in time, and is read once."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from petasos.config.layers import resolve
from petasos.config.secrets import Secrets
from petasos.enforce import (
    Allow,
    Block,
    Enforcer,
    EvaluationFault,
    HostInfo,
    InitGate,
    Limits,
    SettingsSnapshot,
    ToolCall,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_LIMIT = 1.0
# For a busy machine. A reading that is waited for never ends at all.
_MARGIN = 10.0
_NO_TIME = (
    "[BLOCKED by Petasos] Tool 'terminal' was NOT executed. "
    "Petasos ran out of time checking this call. A shorter or simpler one may pass."
)
_BUSY = (
    "[BLOCKED by Petasos] Tool 'terminal' was NOT executed. "
    "Petasos is still busy with an earlier call, so it could not check this one in time. "
    "Try again in a minute. If this does not clear, a person should restart Hermes."
)


class _Reader:
    """Stands in for the reading of a command, and does not return until it is let go."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.let_go = threading.Event()

    def __call__(self, _tool: str, params: Any, **_options: object) -> None:
        self.started.append(params["command"])
        self.let_go.wait(60)


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> _Reader:
    stuck = _Reader()
    monkeypatch.setattr("petasos.guard.selfmod.recognize", stuck)
    monkeypatch.setattr("petasos.enforce.guardrail.recognize", stuck)
    return stuck


class _Sink:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def emit(self, event: object) -> bool:
        assert isinstance(event, dict)
        self.events.append(event)
        return True


@pytest.fixture
def build(reader: _Reader) -> Iterator[Callable[..., tuple[Enforcer, _Sink]]]:
    made: list[tuple[Enforcer, InitGate | None]] = []

    def make(phase: str, fail_mode: str) -> tuple[Enforcer, _Sink]:
        config = resolve({"role": "general", "overrides": {"fail_mode": fail_mode}}).config
        snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
        gate = None
        if phase == "starting":
            gate = InitGate.held(skip_wait=True)
        elif phase == "failed":
            gate = InitGate.failed("backend missing")
        fault = EvaluationFault()
        sink = _Sink()
        enforcer = Enforcer(
            lambda: snapshot,
            host=HostInfo(redactor=lambda text, **_options: text),
            registry=(),
            limits=Limits(eval_timeout_s=_LIMIT),
            events=sink,
            init=gate,
            evaluation=fault,
        )
        made.append((enforcer, gate))
        enforcer.start()
        if phase != "starting":
            assert enforcer.settle(10)
        if phase == "broken":
            fault.arm("error")
        return enforcer, sink

    yield make
    reader.let_go.set()
    for enforcer, gate in made:
        if gate is not None:
            gate.release()
        enforcer.close()


def _timed(enforcer: Enforcer, command: str, session: str = "s") -> object:
    begun = time.monotonic()
    decision = enforcer.tool_call(ToolCall("terminal", {"command": command}, session=session))
    assert time.monotonic() - begun < _LIMIT + _MARGIN
    return decision


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
def test_a_reading_that_never_ends_is_refused_in_time_and_not_started_again(
    build: Callable[..., tuple[Enforcer, _Sink]], reader: _Reader, fail_mode: str
) -> None:
    enforcer, sink = build("ready", fail_mode)
    refused = _timed(enforcer, "first")
    assert isinstance(refused, Block)
    assert refused.message == _NO_TIME
    assert reader.started == ["first"]
    # One thread checks every call, so the next one waits its own time out, in any conversation.
    waited = _timed(enforcer, "second", session="other")
    assert isinstance(waited, Block)
    assert waited.message == _BUSY
    assert reader.started == ["first"]
    assert {row["reason"] for row in sink.events} == {
        "guard evaluation unavailable: evaluation_timeout"
    }
    assert enforcer.session_tier("s") == "none"

    # Once the reading ends, calls are checked again. The one given up on is not read late.
    reader.let_go.set()
    assert isinstance(_timed(enforcer, "third"), Allow)
    assert reader.started == ["first", "third"]


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
@pytest.mark.parametrize("phase", ["starting", "failed", "broken"])
def test_the_reading_outside_the_guard_has_the_same_limit(
    build: Callable[..., tuple[Enforcer, _Sink]], reader: _Reader, phase: str, fail_mode: str
) -> None:
    enforcer, sink = build(phase, fail_mode)
    for command in ("first", "second"):
        refused = _timed(enforcer, command)
        assert isinstance(refused, Block)
        if fail_mode == "open" and phase != "broken" and command == "first":
            # A clean scan would have let this call through.
            assert "Petasos could not read part of this command" in refused.message
        elif phase == "broken" and command == "second":
            assert refused.message == _BUSY
        else:
            assert "Parameter scan unavailable" in refused.message
    assert reader.started == ["first"]
    unread = [row for row in sink.events if row["event_type"] == "unread_text"]
    assert [row["reason"] for row in unread] == ["the call took too long to read"] * (
        1 if phase == "broken" else 2
    )


def test_a_tool_that_only_reads_is_let_through_and_recorded(
    build: Callable[..., tuple[Enforcer, _Sink]], reader: _Reader
) -> None:
    enforcer, sink = build("ready", "degraded")
    assert isinstance(_timed(enforcer, "first"), Block)
    begun = time.monotonic()
    assert isinstance(enforcer.tool_call(ToolCall("read_file", {"path": "a"}, session="s")), Allow)
    assert time.monotonic() - begun < _LIMIT + _MARGIN
    assert sink.events[-1]["event_type"] == "passed_unchecked"


_REAL = """
import json, os, sys, time
from petasos.config.layers import resolve
from petasos.config.secrets import Secrets
from petasos.enforce import Enforcer, HostInfo, Limits, SettingsSnapshot, ToolCall

config = resolve({"role": "general"}).config
snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
owned = frozenset({os.path.abspath("owned/config.yaml")})
enforcer = Enforcer(
    lambda: snapshot,
    host=HostInfo(protected_paths=lambda: owned),
    registry=(),
    limits=Limits(eval_timeout_s=2.0),
)
enforcer.start()
assert enforcer.settle(30)
rows = []
for session, command in (("a", "ln -s l/x l; rm l/y"), ("a", "ls"), ("b", "ls")):
    begun = time.monotonic()
    decision = enforcer.tool_call(ToolCall("terminal", {"command": command}, session=session))
    rows.append([type(decision).__name__, time.monotonic() - begun])
print(json.dumps(rows), flush=True)
os._exit(0)  # The reading may still run.
"""


def test_a_link_that_leads_through_itself_gets_an_answer_in_time(tmp_path: Path) -> None:
    """The guard's own reading, in a process of its own, because it may not end."""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
    done = subprocess.run(
        [sys.executable, "-c", _REAL],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    rows = json.loads(done.stdout)
    assert all(seconds < 2.0 + _MARGIN for _answer, seconds in rows), rows
    print(rows)
