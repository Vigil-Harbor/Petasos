"""Load each scanner once, and claim nothing before it has loaded."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

from petasos.config import resolve
from petasos.config.secrets import Secrets
from petasos.enforce import (
    Allow,
    Block,
    Enforcer,
    HostInfo,
    ManualClock,
    SettingsSnapshot,
    ToolCall,
)
from petasos.enforce.decisions import Approve
from petasos.hermes.dashboard import playground
from petasos.model import Position, ScanFinding, ScanResult, Severity
from petasos.scanners.minimal import MinimalScanner
from petasos.scanners.registry import ScannerSpec

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.model import Direction

_ADDRESS = "someone@example.org"


def _spec(build: Any) -> ScannerSpec:
    return ScannerSpec(
        id="presidio",
        label="Presidio",
        extra="presidio",
        detects=frozenset({"pii"}),
        section="presidio",
        default_enabled="auto",
        build=build,
    )


async def test_a_read_that_runs_out_of_time_still_runs_and_says_so() -> None:
    class Slow(MinimalScanner):
        name = "presidio"

        async def scan(
            self, text: str, *, direction: Direction = "inbound", session_id: str | None = None
        ) -> ScanResult:
            await asyncio.sleep(30)
            return await super().scan(text, direction=direction, session_id=session_id)

    body = await playground.try_input(
        {},
        tool="read_file",
        arguments={"path": "notes.txt"},
        registry=(_spec(lambda _s, _c: Slow()),),
        time_budget=0.02,
    )
    assert body["timed_out"] is True
    assert body["outcome"]["code"] == "allow"
    assert "did not finish" in body["outcome"]["sentence"]
    assert "would run anyway" in body["outcome"]["sentence"]
    assert body["checks_incomplete"] is True
    assert not any(row["participated"] for row in body["scanners"])


class _Load:
    """A detector whose first scan loads an engine, and a count of the loads."""

    def __init__(self, seconds: float = 0.0, errors: int = 0) -> None:
        self.gate = threading.Event()
        self.gate.set()
        self.seconds = seconds
        self.errors = errors
        self.loads = 0
        self.trials = playground.TrialScanners()

    def build(self, _section: Any, _context: Any) -> Any:
        load = self

        class Detector:
            name = "presidio"
            ready = False

            def _ensure_loaded(self) -> None:
                if self.ready:
                    return
                load.loads += 1
                time.sleep(load.seconds)
                load.gate.wait(5)
                if load.loads <= load.errors:
                    raise RuntimeError("the engine did not load")
                self.ready = True

            async def scan(
                self, text: str, *, direction: Direction = "inbound", session_id: str | None = None
            ) -> ScanResult:
                try:
                    await asyncio.to_thread(self._ensure_loaded)
                except RuntimeError as error:
                    return ScanResult(self.name, (), 0.0, error=str(error))
                at = text.find(_ADDRESS)
                if at < 0:
                    return ScanResult(self.name, (), 0.0)
                found = (
                    ScanFinding(
                        rule_id="petasos.presidio.email_address",
                        finding_type="pii",
                        severity=Severity.HIGH,
                        confidence=1.0,
                        message="Personal information.",
                        scanner_name=self.name,
                        position=Position(at, at + len(_ADDRESS)),
                    ),
                )
                return ScanResult(self.name, found, 0.0)

        return Detector()

    async def check(self, **changes: Any) -> dict[str, Any]:
        return await playground.try_input(
            {"overrides": {"anonymization": {"enabled": True, "mode": "replace"}}},
            text=f"Write to {_ADDRESS} today.",
            registry=(_spec(self.build),),
            redactor=lambda value, **_kwargs: value,
            trials=self.trials,
            **changes,
        )


async def test_a_scanner_slower_to_load_than_a_scan_may_take_still_checks_the_input() -> None:
    """Loading is not spent from the scan's own time, and happens once."""
    slow = _Load(seconds=0.3)
    first = await slow.check(time_budget=0.2)
    again = await slow.check(time_budget=0.2)
    for body in (first, again):
        assert body["timed_out"] is False
        assert body["anonymized"] == "Write to <EMAIL_ADDRESS_1> today."
        assert body["scanners"][1]["participated"] is True
    assert slow.loads == 1


async def test_checks_during_a_load_say_so_and_then_share_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing is reported as allowed while the scanners load, and no load is repeated."""
    held = _Load()
    held.gate.clear()
    monkeypatch.setattr(playground, "START_WAIT_S", 0.05)
    try:
        bodies = await asyncio.gather(*(held.check() for _ in range(8)))
    finally:
        held.gate.set()
    for body in bodies:
        assert body["outcome"]["code"] == "starting"
        assert body["checks_incomplete"] is True
        assert body["findings"] == []
        assert body["scanners"] == []
        assert body["anonymized"] is None
        assert body["risk"]["score"] is None
    monkeypatch.setattr(playground, "START_WAIT_S", 5.0)
    done = await held.check()
    assert done["outcome"]["code"] == "allow"
    assert done["anonymized"] == "Write to <EMAIL_ADDRESS_1> today."
    assert held.loads == 1


async def test_a_scanner_that_did_not_load_is_loaded_again() -> None:
    """A failed load is reported for that check and does not outlive it."""
    flaky = _Load(errors=2)
    first = await flaky.check()
    assert first["scanners"][1]["participated"] is False
    second = await flaky.check()
    assert second["scanners"][1]["participated"] is True


async def test_live_and_trial_settings_each_keep_their_scanner() -> None:
    """Comparing two scanner settings does not load on every check; a third replaces the oldest."""
    load = _Load()

    def trial(threshold: float) -> dict[str, Any]:
        return {"overrides": {"scanners": {"presidio": {"score_threshold": threshold}}}}

    for _ in range(3):
        await load.check()
        await load.check(candidate=trial(0.6))
    assert load.loads == 2
    await load.check(candidate={"overrides": {"scanners": {"presidio": {"enabled": "on"}}}})
    assert load.loads == 2
    for threshold in (0.7, 0.8, 0.9):
        await load.check(candidate=trial(threshold))
    assert len(load.trials._loaded) == playground._KEEP_EACH


_WRITE = {"path": "notes.txt", "content": "hello"}


def _document(fail_mode: str, posture: str, timeout: float) -> dict[str, Any]:
    return {
        "overrides": {
            "fail_mode": fail_mode,
            "tools": {"dangerous_posture": posture},
            "scanners": {"timeout_seconds": timeout},
        }
    }


@pytest.mark.parametrize("fail_mode", ["open", "degraded", "closed"])
@pytest.mark.parametrize("posture", ["block", "approve"])
@pytest.mark.parametrize("tool", ["write_file", "read_file"])
async def test_a_load_longer_than_the_time_limit_says_what_the_first_live_call_gets(
    tmp_path: Path, fail_mode: str, posture: str, tool: str
) -> None:
    """The trial loads before its timer starts and a live call does not, so hold it to one."""
    document = _document(fail_mode, posture, 0.2)
    snapshot = SettingsSnapshot(
        armed=True,
        config=resolve(document).config,
        secrets=Secrets(),
        token=1,
        error=None,
    )
    enforcer = Enforcer(
        lambda: snapshot,
        host=HostInfo(subagent_hooks=False, approve_directive=True),
        clock=ManualClock(monotonic=1_000.0),
        spool_path=str(tmp_path / "events.jsonl"),
        registry=(_spec(_Load(seconds=1.0).build),),
    )

    def first_call() -> object:
        enforcer.start()
        enforcer.settle(20)
        try:
            return enforcer.tool_call(ToolCall(tool=tool, args=_WRITE, session="s"))
        finally:
            enforcer.close()

    live = await asyncio.to_thread(first_call)
    slow = _Load(seconds=1.0)
    body = await playground.try_input(
        document, tool=tool, arguments=_WRITE, registry=(_spec(slow.build),), trials=slow.trials
    )
    assert body["outcome"]["label"] == "Allowed"
    said = {Allow: None, Block: "Blocked", Approve: "Asks a person"}[type(live)]
    if said is None:
        assert body["cold_start"] is None
        return
    assert body["cold_start"]["expected"] is True
    assert f"the answer is: {said}." in body["cold_start"]["sentence"]
    assert "allow a check 0.2 seconds" in body["cold_start"]["sentence"]


async def test_a_load_inside_the_time_limit_is_told_as_a_possibility() -> None:
    quick = _Load()
    body = await playground.try_input(
        _document("closed", "block", 10.0),
        tool="write_file",
        arguments=_WRITE,
        registry=(_spec(quick.build),),
        trials=quick.trials,
    )
    assert body["outcome"]["label"] == "Allowed"
    assert body["cold_start"]["expected"] is False
    assert "If that takes longer than the 10 seconds" in body["cold_start"]["sentence"]


async def test_nothing_is_said_of_loading_when_no_check_loads() -> None:
    body = await playground.try_input({}, tool="write_file", arguments=_WRITE, registry=())
    assert body["cold_start"] is None
