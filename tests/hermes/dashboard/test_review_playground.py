"""Bound trial work even after a caller stops waiting."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from petasos.hermes.dashboard import playground
from petasos.scanners.minimal import MinimalScanner
from petasos.scanners.registry import ScannerSpec

if TYPE_CHECKING:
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
