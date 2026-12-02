"""Bound trial work even after a caller stops waiting."""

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


async def test_abandoned_compositions_do_not_fill_the_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    spec = (_spec(build),)
    try:
        first = asyncio.create_task(playground.try_input({}, text="hello", registry=spec))
        assert await asyncio.wait_for(asyncio.to_thread(entered.wait), 1)
        rest = await asyncio.gather(
            *(playground.try_input({}, text="hello", registry=spec) for _ in range(8))
        )
        assert (await first)["outcome"]["code"] == "allow"
        assert all(body["outcome"]["code"] == "allow" for body in rest)
        assert maximum == 1
    finally:
        release.set()
    # The slot is reusable once the original worker, rather than its awaiter, finishes.
    for _ in range(100):
        with gate:
            if running == 0:
                break
        await asyncio.sleep(0.001)
    for _ in range(100):
        body = await playground.try_input({}, text="hello", registry=spec)
        if body["scanners"][1]["participated"]:
            break
        await asyncio.sleep(0.001)
    assert body["scanners"][1]["participated"] is True
