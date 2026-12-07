"""One scanner build is shared. A trial that cannot join it says it is still starting."""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING, Any

from petasos.hermes.dashboard import playground
from petasos.scanners.minimal import MinimalScanner
from petasos.scanners.registry import ScannerSpec

if TYPE_CHECKING:
    import pytest

    from petasos.model import Direction, ScanResult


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


async def test_cancelled_tool_scan_has_no_verdict() -> None:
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
    assert body["outcome"]["code"] == "none"
    assert body["checks_incomplete"] is True
    assert not any(row["participated"] for row in body["scanners"])


async def test_overlapping_checks_share_one_slow_build(monkeypatch: pytest.MonkeyPatch) -> None:
    """Checks that arrive while a build is running reuse it and do not start another."""
    release = threading.Event()
    entered = threading.Event()
    running = 0
    maximum = 0
    gate = threading.Lock()

    class Extra(MinimalScanner):
        name = "presidio"

    def build(_section: Any, _context: Any) -> MinimalScanner:
        nonlocal running, maximum
        with gate:
            running += 1
            maximum = max(maximum, running)
        entered.set()
        release.wait(3)
        with gate:
            running -= 1
        return Extra()

    monkeypatch.setattr(playground, "COMPOSE_BUDGET_S", 0.02)
    playground._reset_shared_composition()
    spec = (_spec(build),)
    first = asyncio.create_task(playground.try_input({}, text="hello", registry=spec))
    try:
        assert await asyncio.wait_for(asyncio.to_thread(entered.wait), 1)
        rest = [
            asyncio.create_task(playground.try_input({}, text="hello", registry=spec))
            for _ in range(8)
        ]
        release.set()
        bodies = await asyncio.wait_for(asyncio.gather(first, *rest), 2)
    finally:
        release.set()
        playground._reset_shared_composition()
    assert maximum == 1
    assert all(body["scanners"][1]["participated"] for body in bodies)
    assert all(body.get("starting") is not True for body in bodies)


async def test_a_different_trial_says_the_checks_are_still_starting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A trial that cannot use the build already running is not a finished preview."""
    release = threading.Event()
    entered = threading.Event()
    other_builds = 0

    class Extra(MinimalScanner):
        name = "presidio"

    def build(_section: Any, _context: Any) -> MinimalScanner:
        entered.set()
        release.wait(3)
        return Extra()

    def other(_section: Any, _context: Any) -> MinimalScanner:
        nonlocal other_builds
        other_builds += 1
        return Extra()

    monkeypatch.setattr(playground, "COMPOSE_BUDGET_S", 0.05)
    playground._reset_shared_composition()
    holder = asyncio.create_task(playground.try_input({}, text="hello", registry=(_spec(build),)))
    try:
        assert await asyncio.wait_for(asyncio.to_thread(entered.wait), 1)
        started = asyncio.get_running_loop().time()
        body = await playground.try_input({}, text="hello", registry=(_spec(other),))
        waited = asyncio.get_running_loop().time() - started
    finally:
        release.set()
        await holder
        playground._reset_shared_composition()
    assert waited < 1
    assert other_builds == 0
    assert body["starting"] is True
    assert body["decision"] == "none"
    assert body["timed_out"] is False
    assert body["anonymized"] is None
    assert body["outcome"]["code"] == "starting"
    assert "Check" in body["outcome"]["sentence"]
    assert body["anonymization"]["code"] == "unfinished"
    assert all(not row["participated"] for row in body["scanners"])
    assert "still starting" in body["scanners"][0]["reason"].casefold()


async def test_the_first_check_finishes_a_build_past_the_steady_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A build slower than the steady budget still returns the hidden-text preview."""
    from petasos.model import Position, ScanFinding, ScanResult, Severity

    class Personal:
        name = "presidio"

        def availability(self) -> tuple[bool, None, None]:
            return True, None, None

        def _ensure_loaded(self) -> None:
            import time

            time.sleep(0.12)
            self.loaded = True

        async def scan(
            self, text: str, *, direction: str = "inbound", session_id: str | None = None
        ) -> ScanResult:
            del direction, session_id
            assert getattr(self, "loaded", False)
            address = "someone@example.org"
            start = text.find(address)
            findings: tuple[ScanFinding, ...] = ()
            if start >= 0:
                findings = (
                    ScanFinding(
                        rule_id="petasos.presidio.email_address",
                        finding_type="pii",
                        severity=Severity.HIGH,
                        confidence=1.0,
                        message="Personal information.",
                        scanner_name=self.name,
                        position=Position(start, start + len(address)),
                    ),
                )
            return ScanResult(scanner_name=self.name, findings=findings, duration_ms=0.0)

    calls = 0

    def build(_section: Any, _context: Any) -> Personal:
        nonlocal calls
        calls += 1
        return Personal()

    monkeypatch.setattr(playground, "COMPOSE_BUDGET_S", 0.02)
    playground._reset_shared_composition()
    spec = (_spec(build),)
    text = "Please contact someone@example.org about the meeting."
    candidate = {"overrides": {"anonymization": {"enabled": True, "mode": "replace"}}}
    try:
        shown = await playground.try_input(
            {},
            text=text,
            registry=spec,
            candidate=candidate,
            redactor=lambda value, **_kwargs: value,
        )
        again = await playground.try_input(
            {},
            text=text,
            registry=spec,
            candidate=candidate,
            redactor=lambda value, **_kwargs: value,
        )
    finally:
        playground._reset_shared_composition()
    assert shown["anonymized"] == "Please contact <EMAIL_ADDRESS_1> about the meeting."
    assert shown["anonymization"]["code"] == "hidden"
    assert shown["timed_out"] is False
    assert shown.get("starting") is not True
    assert again["anonymized"] == shown["anonymized"]
    assert calls == 1
