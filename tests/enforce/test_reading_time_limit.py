"""A call whose reading never ends gets its answer in time, and is read once."""

from __future__ import annotations

import asyncio
import gc
import json
import os
import subprocess
import sys
import threading
import time
import warnings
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
from petasos.enforce.runtime import AsyncBridge
from petasos.guard.surface import GuardrailSurface
from petasos.scanners.minimal import MinimalScanner

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# Put together here, so that the file holds nothing shaped like a token.
_VALUE = "ghp" + "_" + "".join(chr(97 + i * 7 % 26) + str(i * 3 % 10) for i in range(18))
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
_NOT_UP = (
    "[BLOCKED by Petasos] Tool 'terminal' was NOT executed. "
    "Parameter scan unavailable (scanner degraded); blocked by fail-mode policy."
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

    def make(phase: str, fail_mode: str, **host: Any) -> tuple[Enforcer, _Sink]:
        overrides = {"fail_mode": fail_mode, "egress": {"sink_tools": ["web_search"]}}
        config = resolve({"role": "general", "overrides": overrides}).config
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
            host=HostInfo(redactor=lambda text, **_options: text, **host),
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
@pytest.mark.parametrize("phase", ["starting", "failed"])
def test_the_reading_before_the_guard_is_up_has_the_same_limit(
    build: Callable[..., tuple[Enforcer, _Sink]], reader: _Reader, phase: str, fail_mode: str
) -> None:
    enforcer, sink = build(phase, fail_mode)
    for command, late in (("first", _NO_TIME), ("second", _BUSY)):
        refused = _timed(enforcer, command)
        assert isinstance(refused, Block)
        # Only ``open`` lets a clean call through here, so only there is its own time the
        # reason. A call that an earlier one held up is told so everywhere.
        assert refused.message == (_NOT_UP if fail_mode != "open" and late == _NO_TIME else late)
    assert reader.started == ["first"]
    unread = [row["reason"] for row in sink.events if row["event_type"] == "unread_text"]
    assert unread == ["the call took too long to read", "an earlier call was still being read"]


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
def test_a_reading_after_a_check_that_broke_does_not_hold_up_the_next_call(
    build: Callable[..., tuple[Enforcer, _Sink]],
    reader: _Reader,
    monkeypatch: pytest.MonkeyPatch,
    fail_mode: str,
) -> None:
    monkeypatch.setattr("petasos.guard.selfmod.recognize", lambda *_args, **_options: None)
    enforcer, _sink = build("broken", fail_mode)
    refused = _timed(enforcer, "first")
    assert isinstance(refused, Block)
    assert refused.message == _NOT_UP
    assert reader.started == ["first"]
    enforcer._core.fault = EvaluationFault()
    assert isinstance(_timed(enforcer, "second", session="other"), Allow)


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
@pytest.mark.parametrize("phase", ["ready", "starting", "failed"])
def test_a_tool_that_sends_never_goes_ahead_unchecked_behind_a_stuck_reading(
    build: Callable[..., tuple[Enforcer, _Sink]], reader: _Reader, phase: str, fail_mode: str
) -> None:
    enforcer, _sink = build(phase, fail_mode)
    assert isinstance(_timed(enforcer, "first"), Block)
    search = ToolCall("web_search", {"query": f"what is {_VALUE}"}, session="other")
    refused = enforcer.tool_call(search)
    assert isinstance(refused, Block)
    # Before the guard is up, the built-in scan does not wait for the reading.
    held = "Petasos is still busy" if phase == "ready" else "key, token or password"
    assert held in refused.message
    assert reader.started == ["first"]


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
def test_a_tool_that_sends_is_refused_when_its_own_check_runs_out_of_time(
    build: Callable[..., tuple[Enforcer, _Sink]], fail_mode: str
) -> None:
    enforcer, _sink = build("ready", fail_mode)
    for tool, allowed in (("web_search", False), ("read_file", True)):
        enforcer._core.fault.arm("timeout", timeout_s=0.5)
        decision = enforcer.tool_call(ToolCall(tool, {"query": "tide times"}, session="s"))
        assert isinstance(decision, Allow) is allowed
        if isinstance(decision, Block):
            assert "Petasos ran out of time checking this call" in decision.message


@pytest.mark.parametrize("phase", ["starting", "failed"])
def test_the_hosts_own_list_counts_toward_the_limit(
    build: Callable[..., tuple[Enforcer, _Sink]], reader: _Reader, phase: str
) -> None:
    def surface() -> GuardrailSurface:
        # The end of the call was set before this, so it is past at ``over``. The refusal
        # can come a moment early: a wait may end before the clock says so.
        over = time.monotonic() + _LIMIT
        reader.let_go.wait(60)
        while time.monotonic() <= over:
            time.sleep(0.01)
        return GuardrailSurface()

    enforcer, _sink = build(phase, "open", guardrail_surface=surface)
    refused = _timed(enforcer, "first")
    assert isinstance(refused, Block)
    assert refused.message == _NO_TIME
    # The list comes after the time is up, and nothing is read with it.
    reader.let_go.set()
    enforcer.close()
    assert reader.started == []


@pytest.fixture
def late_loop(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """Make the named thread come up after the time of a call is over."""
    original = asyncio.new_event_loop

    def delay(name: str) -> None:
        def new_loop() -> asyncio.AbstractEventLoop:
            if threading.current_thread().name == name:
                time.sleep(_LIMIT * 1.3)
            return original()

        monkeypatch.setattr("petasos.enforce.runtime.asyncio.new_event_loop", new_loop)

    return delay


@pytest.mark.parametrize("phase", ["starting", "failed"])
def test_a_reading_thread_that_comes_up_late_does_not_read(
    build: Callable[..., tuple[Enforcer, _Sink]],
    reader: _Reader,
    late_loop: Callable[[str], None],
    phase: str,
) -> None:
    asked: list[None] = []

    def surface() -> GuardrailSurface:
        asked.append(None)
        return GuardrailSurface()

    enforcer, _sink = build(phase, "open", guardrail_surface=surface)
    late_loop("petasos-reading")
    refused = _timed(enforcer, "echo hello")
    assert isinstance(refused, Block)
    assert refused.message == _NO_TIME
    time.sleep(_LIMIT * 0.6)
    assert not asked and not reader.started


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
@pytest.mark.parametrize("phase", ["ready", "starting", "failed"])
def test_a_sending_tool_is_refused_when_the_checking_thread_comes_up_late(
    build: Callable[..., tuple[Enforcer, _Sink]],
    late_loop: Callable[[str], None],
    phase: str,
    fail_mode: str,
) -> None:
    enforcer, _sink = build(phase, fail_mode)
    late_loop("petasos-async")
    refused = enforcer.tool_call(ToolCall("web_search", {"query": "tide times"}, session="s"))
    assert isinstance(refused, Block)
    assert "Petasos ran out of time checking this call" in refused.message


def test_an_answer_that_comes_after_the_deadline_is_not_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bridge = AsyncBridge()

    async def answer() -> str:
        return "allow"

    original = bridge._submit

    def wake_late(*args: Any) -> Any:
        result = original(*args)
        time.sleep(0.3)
        return result

    began = threading.Event()
    try:
        assert bridge.run(answer, time.monotonic() + 10, began) == "allow"
        assert began.is_set()
        monkeypatch.setattr(bridge, "_submit", wake_late)
        with pytest.raises(TimeoutError):
            bridge.run(answer, time.monotonic() + 0.25, threading.Event())
    finally:
        bridge.close()


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
def test_a_reading_tool_that_sends_is_scanned_after_a_check_that_broke(
    build: Callable[..., tuple[Enforcer, _Sink]], monkeypatch: pytest.MonkeyPatch, fail_mode: str
) -> None:
    enforcer, _sink = build("broken", fail_mode)

    def search(text: str) -> object:
        return enforcer.tool_call(ToolCall("web_search", {"query": text}, session="s"))

    refused = search(f"what is {_VALUE}")
    assert isinstance(refused, Block)
    assert "key, token or password" in refused.message
    # Without a finding it is judged as a tool that acts, by the failure policy.
    assert isinstance(search("tide times"), Allow) is (fail_mode == "open")
    assert isinstance(enforcer.tool_call(ToolCall("read_file", {"path": "a"}, session="s")), Allow)


@pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
@pytest.mark.parametrize("phase", ["broken", "starting", "failed"])
def test_a_reading_tool_that_sends_is_refused_when_nothing_could_scan_it(
    build: Callable[..., tuple[Enforcer, _Sink]],
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    fail_mode: str,
) -> None:
    enforcer, _sink = build(phase, fail_mode)

    def no_scanner() -> object:
        raise RuntimeError("no scanner")

    monkeypatch.setattr(enforcer._core, "fallback_scanner", no_scanner)
    for tool, allowed in (("web_search", False), ("read_file", True)):
        decision = enforcer.tool_call(ToolCall(tool, {"query": "tide times"}, session="s"))
        assert isinstance(decision, Allow) is allowed


def test_the_scan_at_the_start_and_the_guard_share_one_limit(
    build: Callable[..., tuple[Enforcer, _Sink]],
    reader: _Reader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checks come up while the first scan runs, so the guard decides after it."""
    enforcer, _sink = build("starting", "open")
    scanner = enforcer._core.fallback_scanner()

    class Slow:
        async def scan(self, *args: Any, **options: Any) -> Any:
            assert enforcer._core.gate is not None
            enforcer._core.gate.release()
            assert enforcer.settle(10)
            time.sleep(_LIMIT * 0.6)
            return await scanner.scan(*args, **options)

    def slow(*_args: object, **_options: object) -> None:
        time.sleep(_LIMIT * 0.6)

    monkeypatch.setattr(enforcer._core, "fallback_scanner", Slow)
    monkeypatch.setattr("petasos.guard.selfmod.recognize", slow)
    refused = _timed(enforcer, "first")
    assert isinstance(refused, Block)
    assert "Petasos ran out of time" in refused.message
    assert reader.started == []


@pytest.mark.parametrize("phase", ["ready", "starting", "failed"])
def test_no_step_starts_after_the_deadline(
    build: Callable[..., tuple[Enforcer, _Sink]],
    reader: _Reader,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
) -> None:
    """The first look at the host's list runs long. Nothing comes after it."""
    begun: list[tuple[str, float]] = []
    looked = threading.Event()

    def look(name: str, answer: Any) -> Callable[..., Any]:
        def step(*_args: object, **_options: object) -> Any:
            begun.append((name, time.monotonic()))
            if name != "reading" and not looked.is_set():
                looked.set()
                time.sleep(_LIMIT * 1.3)
            return answer

        return step

    enforcer, _sink = build(
        phase,
        "open",
        guardrail_surface=look("surface", GuardrailSurface()),
        protected_paths=look("paths", frozenset({"/home/owned/config.yaml"})),
    )
    monkeypatch.setattr("petasos.guard.selfmod.recognize", look("reading", None))
    monkeypatch.setattr("petasos.enforce.guardrail.recognize", look("reading", None))
    monkeypatch.setattr("petasos.guard.guard.upload_finding", look("upload", None))
    monkeypatch.setattr("petasos.enforce.fallback.upload_finding", look("upload", None))
    scan = MinimalScanner.scan

    async def counted(self: MinimalScanner, *args: Any, **options: Any) -> Any:
        begun.append(("scan", time.monotonic()))
        return await scan(self, *args, **options)

    monkeypatch.setattr(MinimalScanner, "scan", counted)
    started = time.monotonic()
    refused = _timed(enforcer, "echo hello")
    assert isinstance(refused, Block) and refused.message == _NO_TIME
    time.sleep(_LIMIT * 0.6)
    assert looked.is_set()
    assert [name for name, at in begun if at >= started + _LIMIT] == []
    # The thread is free again, so nobody waits behind the call that was given up on.
    assert isinstance(_timed(enforcer, "echo second", session="other"), Allow)


def test_a_call_given_up_on_in_the_queue_leaves_no_warning(
    build: Callable[..., tuple[Enforcer, _Sink]], reader: _Reader
) -> None:
    enforcer, _sink = build("ready", "open")
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        assert isinstance(_timed(enforcer, "first"), Block)
        assert isinstance(_timed(enforcer, "second", session="other"), Block)
        reader.let_go.set()
        assert isinstance(_timed(enforcer, "third"), Allow)
        gc.collect()
    assert not [str(item.message) for item in seen if "never awaited" in str(item.message)]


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
import json, os, sys, threading, time
from petasos.config.layers import resolve
from petasos.config.secrets import Secrets
from petasos.enforce import Enforcer, HostInfo, SettingsSnapshot, ToolCall

config = resolve({"role": "general"}).config
snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
owned = frozenset({os.path.abspath("owned/config.yaml")})
enforcer = Enforcer(lambda: snapshot, host=HostInfo(protected_paths=lambda: owned), registry=())
enforcer.start()
assert enforcer.settle(30)
rows = {}

def call(name, command):
    begun = time.monotonic()
    decision = enforcer.tool_call(ToolCall("terminal", {"command": command}, session=name))
    rows[name] = [type(decision).__name__, time.monotonic() - begun, decision.message
                  if hasattr(decision, "message") else ""]

slow = threading.Thread(target=call, args=("a", sys.argv[1]))
slow.start()
time.sleep(0.5)
call("b", "ls")
slow.join(60)
print(json.dumps(rows), flush=True)
os._exit(0)
"""


@pytest.mark.parametrize("command", ["ln -s l/x l; rm l/y", "ln -s l/config.yaml l; cat l"])
def test_a_link_that_leads_through_itself_holds_nobody_up_for_long(
    tmp_path: Path, command: str
) -> None:
    """The real reading of such a link ends, by itself or by its own five-second stop."""
    done = subprocess.run(
        [sys.executable, "-c", _REAL, command],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    rows = json.loads(done.stdout)
    print(rows)
    answer, seconds, _message = rows["b"]
    assert answer == "Allow", rows
    assert seconds < 5.0 + _MARGIN / 2
    assert "ran out of time" not in rows["a"][2]
