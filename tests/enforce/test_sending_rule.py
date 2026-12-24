"""A tool that sends goes ahead only after its check for keys was completed.

One test for each way a decision can reach ``Allow``. The table is in
docs/architecture/rationale.md, "Tools that send".
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

from petasos.config.layers import resolve
from petasos.config.secrets import Secrets
from petasos.enforce import (
    Allow,
    Approve,
    Block,
    Enforcer,
    EvaluationFault,
    HostInfo,
    InitGate,
    SettingsSnapshot,
    ToolCall,
)
from petasos.model import ScanResult
from petasos.scanners.minimal import MinimalScanner
from petasos.scanners.registry import UnavailableScanner

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# Put together here, so that the file holds nothing shaped like a token.
_VALUE = "ghp" + "_" + "".join(chr(97 + i * 7 % 26) + str(i * 3 % 10) for i in range(18))
_CAP = 1_000_000
_MODES = pytest.mark.parametrize("fail_mode", ["closed", "degraded", "open"])
_PHASES = pytest.mark.parametrize("phase", ["ready", "starting", "failed"])
_UNCHECKED = "could not check the whole call for keys, tokens and passwords"


@pytest.fixture
def build() -> Iterator[Callable[..., Enforcer]]:
    made: list[tuple[Enforcer, InitGate | None]] = []

    def make(
        phase: str = "ready", fail_mode: str = "open", *, scanners: Any = (), **changed: Any
    ) -> Enforcer:
        armed = changed.pop("armed", True)
        overrides = {
            "fail_mode": fail_mode,
            "egress": {"sink_tools": ["web_search"]},
            **changed,
        }
        config = resolve({"role": "general", "overrides": overrides}).config
        snapshot = SettingsSnapshot(armed=armed, config=config, secrets=Secrets(), token=1)
        gate = None
        if phase == "starting":
            gate = InitGate.held(skip_wait=True)
        elif phase == "failed":
            gate = InitGate.failed("backend missing")
        fault = EvaluationFault()
        enforcer = Enforcer(
            lambda: snapshot,
            host=HostInfo(redactor=lambda text, **_options: text, approve_directive=True),
            registry=(),
            scanners=scanners,
            init=gate,
            evaluation=fault,
        )
        made.append((enforcer, gate))
        enforcer.start()
        assert phase == "starting" or enforcer.settle(10)
        assert enforcer._core.phase.name == {"ready": "READY", "failed": "FAILED"}.get(
            phase, "STARTING"
        )
        return enforcer

    yield make
    for enforcer, gate in made:
        if gate is not None:
            gate.release()
        enforcer.close()


def _search(enforcer: Enforcer, text: str = "tide times", tool: str = "web_search") -> object:
    return enforcer.tool_call(ToolCall(tool, {"query": text}, session="s"))


def _refused(decision: object, *words: str) -> None:
    assert isinstance(decision, Block)
    assert any(word in decision.message for word in words), decision.message


@pytest.fixture
def broken_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scan(_self: MinimalScanner, text: str, **_options: object) -> ScanResult:
        return ScanResult("minimal", (), error="broken")

    monkeypatch.setattr(MinimalScanner, "scan", scan)


@_PHASES
@_MODES
def test_a_completed_check_that_finds_nothing_lets_it_go(
    build: Callable[..., Enforcer], phase: str, fail_mode: str
) -> None:
    enforcer = build(phase, fail_mode)
    assert isinstance(_search(enforcer), Allow)
    assert isinstance(_search(enforcer, ""), Allow)
    _refused(_search(enforcer, f"what is {_VALUE}"), "key, token or password was about to leave")


@_PHASES
@_MODES
@pytest.mark.usefixtures("broken_scan")
def test_a_check_that_returns_an_error_is_not_completed(
    build: Callable[..., Enforcer], phase: str, fail_mode: str
) -> None:
    enforcer = build(phase, fail_mode)
    _refused(_search(enforcer, f"what is {_VALUE}"), _UNCHECKED)
    _refused(_search(enforcer), _UNCHECKED)
    # By its name alone too. The failure policy would ask about this one; a yes would send it.
    assert isinstance(_search(enforcer, tool="mcp__mail__send_email"), Block)
    assert isinstance(_search(enforcer, tool="read_file"), Allow)


@_PHASES
@_MODES
def test_the_whole_call_is_checked_or_it_does_not_go(
    build: Callable[..., Enforcer], phase: str, fail_mode: str
) -> None:
    enforcer = build(phase, fail_mode)
    words = "the tide is out. " * (_CAP // 17)
    at_the_end = f"{words[: _CAP - len(_VALUE) - 1]} {_VALUE}"
    assert len(at_the_end) == _CAP
    _refused(_search(enforcer, at_the_end), "key, token or password was about to leave")
    assert isinstance(_search(enforcer, words[:_CAP]), Allow)
    _refused(_search(enforcer, f"{words[:_CAP]} {_VALUE}"), _UNCHECKED)


@_MODES
def test_a_guard_that_raises_leaves_the_built_in_check(
    build: Callable[..., Enforcer], fail_mode: str
) -> None:
    enforcer = build("ready", fail_mode)
    enforcer._core.fault.arm("error")
    assert isinstance(_search(enforcer), Allow) is (fail_mode == "open")
    assert isinstance(_search(enforcer, _VALUE), Block)


@_MODES
@pytest.mark.usefixtures("broken_scan")
def test_a_guard_that_raises_and_a_check_that_fails_let_nothing_go(
    build: Callable[..., Enforcer], fail_mode: str
) -> None:
    enforcer = build("ready", fail_mode)
    enforcer._core.fault.arm("error")
    assert isinstance(_search(enforcer), Block)


@_MODES
def test_a_check_that_runs_out_of_time_is_not_completed(
    build: Callable[..., Enforcer], fail_mode: str
) -> None:
    enforcer = build("ready", fail_mode)
    enforcer._core.fault.arm("timeout", timeout_s=0.05)
    _refused(_search(enforcer), "Petasos ran out of time checking this call")
    assert isinstance(_search(enforcer, tool="read_file"), Allow)


@_MODES
def test_an_error_in_the_enforcer_itself(
    build: Callable[..., Enforcer], monkeypatch: pytest.MonkeyPatch, fail_mode: str
) -> None:
    enforcer = build("ready", fail_mode)

    def broken(*_args: object) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr("petasos.enforce.enforcer.decide", broken)
    _refused(_search(enforcer), _UNCHECKED, "fail-mode policy")
    assert isinstance(_search(enforcer, tool="read_file"), Allow) is (fail_mode == "open")


@_PHASES
@_MODES
def test_an_answer_that_nobody_checked_is_not_passed_on(
    build: Callable[..., Enforcer], monkeypatch: pytest.MonkeyPatch, phase: str, fail_mode: str
) -> None:
    """Whatever way ``decide`` finds to ``Allow``, the rule comes after it."""
    enforcer = build(phase, fail_mode)
    monkeypatch.setattr("petasos.enforce.enforcer.decide", lambda *_args: Allow())
    _refused(_search(enforcer), _UNCHECKED)
    _refused(_search(enforcer, tool="mcp__mail__send_email"), _UNCHECKED)
    assert isinstance(_search(enforcer, tool="read_file"), Allow)


def test_a_rule_that_breaks_lets_nothing_go(
    build: Callable[..., Enforcer], monkeypatch: pytest.MonkeyPatch
) -> None:
    enforcer = build()

    def broken(*_args: object) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr("petasos.enforce.enforcer.decide", lambda *_args: Allow())
    monkeypatch.setattr("petasos.enforce.enforcer.only_checked", broken)
    assert isinstance(_search(enforcer), Block)


def test_a_repeat_gets_the_answer_the_rule_gave(
    build: Callable[..., Enforcer], monkeypatch: pytest.MonkeyPatch
) -> None:
    enforcer = build()
    call = ToolCall(
        "web_search", {"query": "a"}, session="s", host_session="h", turn_id="t", tool_call_id="c"
    )
    assert isinstance(enforcer.tool_call(call), Allow)
    other = replace(call, tool_call_id="d")
    monkeypatch.setattr("petasos.enforce.enforcer.decide", lambda *_args: Allow())
    assert isinstance(enforcer.tool_call(call), Allow)
    for _ in range(2):
        _refused(enforcer.tool_call(other), _UNCHECKED)


@pytest.mark.usefixtures("broken_scan")
def test_an_earlier_yes_to_a_failed_check_does_not_cover_a_tool_that_sends(
    build: Callable[..., Enforcer], monkeypatch: pytest.MonkeyPatch
) -> None:
    enforcer = build(fail_mode="degraded", tools={"dangerous_posture": "approve"})
    mail = "mcp__mail__send_email"
    assert isinstance(_search(enforcer, tool="write_file"), Approve)
    _refused(_search(enforcer, tool=mail), _UNCHECKED)
    monkeypatch.setattr(enforcer._core.book, "degraded_recorded", lambda _session: True)
    assert isinstance(_search(enforcer, tool="write_file"), Allow)
    _refused(_search(enforcer, tool=mail), _UNCHECKED)


def test_another_scanner_that_is_missing_does_not_matter(build: Callable[..., Enforcer]) -> None:
    enforcer = build(scanners=(UnavailableScanner("presidio", "not available"),))
    assert isinstance(_search(enforcer), Allow)


@_MODES
def test_a_tool_on_the_exempt_list_is_checked_all_the_same(
    build: Callable[..., Enforcer], fail_mode: str
) -> None:
    enforcer = build("ready", fail_mode, tools={"exempt": ["web_search"]})
    assert isinstance(_search(enforcer), Allow)
    assert isinstance(_search(enforcer, _VALUE), Block)


@pytest.mark.usefixtures("broken_scan")
@pytest.mark.parametrize(
    "off", [{"armed": False}, {"tools": {"enabled": False}}, {"egress": {"sink_tools": []}}]
)
def test_a_person_who_turned_the_check_off_has_turned_it_off(
    build: Callable[..., Enforcer], off: dict[str, Any]
) -> None:
    assert isinstance(_search(build(**off), _VALUE), Allow)
