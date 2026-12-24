"""What the enforcer writes down when settings are refused or a check fails."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import (
    Allow,
    Block,
    Enforcer,
    EvaluationFault,
    HostInfo,
    InitGate,
    ManualClock,
    SettingsSnapshot,
    ToolCall,
    verify_event,
)
from petasos.enforce.events import verification_key
from petasos.model import ScanFinding, ScanResult, Severity

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

_CALL = ToolCall("write_file", {"content": "hello"}, session="s")


class _Events:
    def __init__(self) -> None:
        self.rows: list[Mapping[str, Any]] = []
        self.accepting = True

    def emit(self, event: Mapping[str, object]) -> bool:
        if self.accepting:
            self.rows.append(event)
        return self.accepting

    def of(self, kind: str) -> list[Mapping[str, Any]]:
        return [row for row in self.rows if row["event_type"] == kind]


class _Settings:
    def __init__(self) -> None:
        self.token = 0
        self.good()

    def good(self, config: PetasosConfig | None = None) -> None:
        self.token += 1
        self.now = SettingsSnapshot(
            armed=True, config=config or PetasosConfig(), secrets=Secrets(), token=self.token
        )

    def bad(self, error: str) -> None:
        self.token += 1
        self.now = SettingsSnapshot(
            armed=True, config=None, secrets=Secrets(), token=self.token, error=error
        )

    def __call__(self) -> SettingsSnapshot:
        return self.now


@pytest.fixture
def events() -> _Events:
    return _Events()


@pytest.fixture
def settings() -> _Settings:
    return _Settings()


@pytest.fixture
def enforcer(events: _Events, settings: _Settings) -> Iterator[Enforcer]:
    built = Enforcer(
        settings,
        host=HostInfo(redactor=lambda text, **_options: text),
        clock=ManualClock(monotonic=1_000.0),
        events=events,
    )
    built.start()
    assert built.settle(10)
    try:
        yield built
    finally:
        built.close()


def test_refused_settings_are_recorded_once_per_failure(
    enforcer: Enforcer, events: _Events, settings: _Settings
) -> None:
    settings.bad("level: unknown value")
    for _ in range(3):
        assert isinstance(enforcer.tool_call(_CALL), Allow)
    (first,) = events.of("settings_rejected")
    assert "level: unknown value" in first["reason"]

    settings.bad("role: unknown value")
    enforcer.tool_call(_CALL)
    assert len(events.of("settings_rejected")) == 2

    # The same mistake made again after a good save is a new event.
    settings.good()
    enforcer.tool_call(_CALL)
    settings.bad("role: unknown value")
    enforcer.tool_call(_CALL)
    assert len(events.of("settings_rejected")) == 3


def test_a_refusal_the_sink_could_not_take_is_tried_again(
    enforcer: Enforcer, events: _Events, settings: _Settings
) -> None:
    settings.bad("level: unknown value")
    events.accepting = False
    enforcer.tool_call(_CALL)
    events.accepting = True
    enforcer.tool_call(_CALL)
    assert len(events.of("settings_rejected")) == 1


@pytest.mark.parametrize(
    ("mode", "decision", "kind"),
    [("open", Allow, "passed_unchecked"), ("degraded", Block, "quarantine")],
)
def test_an_internal_failure_is_recorded_whatever_the_answer(
    enforcer: Enforcer,
    events: _Events,
    settings: _Settings,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    decision: type,
    kind: str,
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode=mode))  # type: ignore[arg-type]
    assert isinstance(enforcer.tool_call(_CALL), Allow)

    def broken(*_args: object) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr("petasos.enforce.enforcer.decide", broken)
    assert isinstance(enforcer.tool_call(_CALL), decision)
    (row,) = events.of(kind)
    assert row["tool"] == "write_file"
    assert row["session_id"] == "s"
    assert row["param_scan_degraded"] is True


_READ = ToolCall("read_file", {"path": "notes.txt"}, session="s")


def _starting(settings: _Settings, events: _Events, **options: Any) -> Enforcer:
    return Enforcer(
        settings,
        host=HostInfo(redactor=lambda text, **_options: text),
        clock=ManualClock(monotonic=1_000.0),
        events=events,
        **options,
    )


@pytest.mark.parametrize("failure", [None, "backend missing"])
def test_a_read_let_through_before_the_checks_run_is_recorded_as_unchecked(
    events: _Events, settings: _Settings, failure: str | None
) -> None:
    gate = InitGate(hold=failure is None, error=failure, skip_wait=True)
    built = _starting(settings, events, init=gate)
    built.start()
    if failure is not None:
        built.settle(10)
    basic = "cold_start_degraded" if failure is None else "init_failed"
    try:
        for _ in range(2):
            assert isinstance(built.tool_call(_READ), Allow)
        (row,) = events.of("passed_unchecked")
        assert row["tool"] == "read_file"
        assert (failure or "not up") in row["reason"]
        # Basic checks are claimed only for a call that had them.
        assert not events.of(basic)
        built.tool_call(_CALL)
        (checked,) = events.of(basic)
        assert checked["tool"] == "write_file"
    finally:
        gate.release()
        built.close()


@pytest.mark.parametrize("failure", [None, "backend missing"])
def test_a_reading_tool_that_sends_is_recorded_as_having_had_the_basic_checks(
    events: _Events, settings: _Settings, failure: str | None
) -> None:
    config = PetasosConfig()
    settings.good(replace(config, egress=replace(config.egress, sink_tools=("web_search",))))
    gate = InitGate(hold=failure is None, error=failure, skip_wait=True)
    built = _starting(settings, events, init=gate)
    built.start()
    if failure is not None:
        built.settle(10)
    try:
        search = ToolCall("web_search", {"query": "tide times"}, session="s")
        assert isinstance(built.tool_call(search), Allow)
        (row,) = events.rows
        assert row["event_type"] == ("cold_start_degraded" if failure is None else "init_failed")
        assert row["tool"] == "web_search"
        # A scan that broke is no check, and the record says so.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(built._core, "fallback_scanner", _no_scanner)
            assert isinstance(built.tool_call(search), Allow)
        (unchecked,) = events.of("passed_unchecked")
        assert "arguments not scanned" in unchecked["reason"]
    finally:
        gate.release()
        built.close()


def _no_scanner() -> Any:
    raise RuntimeError("no scanner")


@pytest.mark.parametrize("failure", [None, "backend missing"])
@pytest.mark.parametrize("args", [{}, {"tab": None}, {"tab": ""}])
def test_an_acting_call_with_nothing_to_scan_claims_no_basic_checks(
    events: _Events, settings: _Settings, failure: str | None, args: dict[str, object]
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode="open"))
    gate = InitGate(hold=failure is None, error=failure, skip_wait=True)
    built = _starting(settings, events, init=gate)
    built.start()
    if failure is not None:
        built.settle(10)
    try:
        for _ in range(2):
            assert isinstance(built.tool_call(ToolCall("browser_back", args, session="s")), Allow)
        (row,) = events.rows
        assert row["event_type"] == "passed_unchecked"
        assert row["reason"].startswith("no arguments to scan")
        # The next call that is scanned still gets its own record.
        assert isinstance(built.tool_call(_CALL), Allow)
        assert len(events.rows) == 2
    finally:
        gate.release()
        built.close()


@pytest.mark.parametrize("mode", ["open", "degraded", "closed"])
@pytest.mark.parametrize("fault", ["timeout", "error"])
def test_a_read_let_through_when_its_check_failed_is_recorded_as_unchecked(
    events: _Events, settings: _Settings, mode: str, fault: str
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode=mode))  # type: ignore[arg-type]
    evaluation = EvaluationFault()
    built = _starting(settings, events, evaluation=evaluation)
    built.start()
    assert built.settle(10)
    try:
        evaluation.arm(fault, timeout_s=0.05)
        assert isinstance(built.tool_call(_READ), Allow)
        (row,) = events.of("passed_unchecked")
        assert f"evaluation_{fault}" in row["reason"]
        assert isinstance(built.tool_call(_CALL), Block)
        assert len(events.of("passed_unchecked")) == 1
    finally:
        built.close()


def test_settings_that_stop_petasos_starting_are_recorded(
    events: _Events, settings: _Settings
) -> None:
    config = PetasosConfig()
    hidden = replace(config.anonymization, enabled=True, mode="hash")
    settings.good(replace(config, anonymization=hidden))
    built = _starting(settings, events)
    built.start()
    built.settle(10)
    try:
        (row,) = events.of("settings_rejected")
        assert "hash_key is required" in row["reason"]
    finally:
        built.close()


class _Slow:
    """An optional scanner that gave up, as one does at its own time limit."""

    name = "slow"

    async def scan(self, text: str, **_options: Any) -> ScanResult:
        return ScanResult("slow", (), 0.0, error="timed out after 10 s")


@pytest.mark.parametrize("mode", ["open", "degraded", "closed"])
def test_a_read_is_recorded_when_a_scanner_failed_inside_the_check(
    events: _Events, settings: _Settings, mode: str
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode=mode))  # type: ignore[arg-type]
    built = _starting(settings, events, scanners=(_Slow(),))
    built.start()
    assert built.settle(10)
    try:
        for session in ("s", "s", "other"):
            assert isinstance(built.tool_call(replace(_READ, session=session)), Allow)
        rows = events.of("passed_unchecked")
        assert [row["session_id"] for row in rows] == ["s", "other"]
        assert "not fully scanned" in rows[0]["reason"]
        assert rows[0]["param_scan_degraded"] is True
    finally:
        built.close()


def test_an_acting_call_that_open_lets_through_partly_checked_is_recorded(
    events: _Events, settings: _Settings
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode="open"))
    built = _starting(settings, events, scanners=(_Slow(),))
    built.start()
    assert built.settle(10)
    try:
        for _ in range(2):
            assert isinstance(built.tool_call(_CALL), Allow)
        (row,) = events.rows
        assert row["event_type"] == "passed_unchecked"
        assert row["tool"] == "write_file"
        assert row["reason"] == "arguments not fully scanned: a scanner failed"
    finally:
        built.close()


@pytest.mark.parametrize("calls", [(_READ, _CALL), (_CALL, _READ)])
def test_reads_and_acting_calls_are_recorded_apart(
    events: _Events, settings: _Settings, calls: tuple[ToolCall, ToolCall]
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode="open"))
    built = _starting(settings, events, scanners=(_Slow(),))
    built.start()
    assert built.settle(10)
    try:
        for call in (*calls, *calls):
            assert isinstance(built.tool_call(call), Allow)
        assert [row["tool"] for row in events.rows] == [call.tool for call in calls]
    finally:
        built.close()


def test_a_refused_change_is_not_also_recorded_as_let_through(
    events: _Events, settings: _Settings, tmp_path: Path
) -> None:
    config = PetasosConfig()
    never = replace(config.tools, self_change="never")
    settings.good(replace(config, fail_mode="open", tools=never))
    protected = str(tmp_path / "config.yaml")
    built = Enforcer(
        settings,
        host=HostInfo(protected_paths=lambda: frozenset({protected})),
        clock=ManualClock(monotonic=1_000.0),
        events=events,
        scanners=(_Slow(),),
    )
    built.start()
    assert built.settle(10)
    try:
        call = ToolCall("write_file", {"path": protected, "content": "x"}, session="s")
        assert isinstance(built.tool_call(call), Block)
        assert events.of("guardrail")
        assert not events.of("passed_unchecked")
    finally:
        built.close()


class _Address:
    """A scanner that finds personal details."""

    name = "address"

    async def scan(self, text: str, **_options: Any) -> ScanResult:
        found = ScanFinding(
            rule_id="petasos.presidio.email_address",
            finding_type="pii",
            severity=Severity.HIGH,
            confidence=1.0,
            message="An email address",
            scanner_name=self.name,
        )
        return ScanResult(self.name, (found,))


@pytest.mark.parametrize("mode", ["open", "degraded"])
def test_a_standing_approval_does_not_hide_a_partly_checked_call(
    events: _Events, settings: _Settings, mode: str
) -> None:
    settings.good(replace(PetasosConfig(), fail_mode=mode))  # type: ignore[arg-type]
    built = Enforcer(
        settings,
        host=HostInfo(rule_always_approved=lambda rule: rule == "petasos.degraded"),
        clock=ManualClock(monotonic=1_000.0),
        events=events,
        scanners=(_Slow(), _Address()),
    )
    built.start()
    assert built.settle(10)
    try:
        assert isinstance(built.tool_call(_CALL), Allow)
        (row,) = events.of("passed_unchecked")
        assert row["tool"] == "write_file"
    finally:
        built.close()


def test_a_read_whose_checks_all_ran_leaves_no_record(enforcer: Enforcer, events: _Events) -> None:
    assert isinstance(enforcer.tool_call(_READ), Allow)
    assert not events.of("passed_unchecked")


def test_a_startup_refusal_is_signed(settings: _Settings, tmp_path: Path) -> None:
    config = PetasosConfig()
    hidden = replace(config.anonymization, enabled=True, mode="hash")
    settings.good(replace(config, anonymization=hidden))
    secret = b"k" * 32
    settings.now = replace(settings.now, secrets=Secrets(session_secret=secret))
    log = tmp_path / "events.jsonl"
    built = Enforcer(
        settings,
        host=HostInfo(host_id="host", redactor=lambda text, **_options: text),
        clock=ManualClock(monotonic=1_000.0),
        spool_path=str(log),
    )
    built.start()
    built.settle(10)
    built.close()
    (row,) = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert row["event_type"] == "settings_rejected"
    assert verify_event(row, verification_key(secret))
