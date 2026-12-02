"""Caller cancellation is an inspection outcome, not scanner-health evidence."""

import asyncio

from petasos.config.schema import from_mapping
from petasos.config.sections import PetasosConfig
from petasos.model import Direction, ScanResult
from petasos.pipeline import Pipeline
from petasos.scanners.minimal import MinimalScanner


class _WaitingScanner(MinimalScanner):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    @property
    def name(self) -> str:
        return "waiting"

    async def scan(
        self, text: str, *, direction: Direction = "inbound", session_id: str | None = None
    ) -> ScanResult:
        self.started.set()
        await asyncio.Event().wait()
        return await super().scan(text, direction=direction, session_id=session_id)


async def test_caller_cancel_preserves_timeout_streak_and_health() -> None:
    scanner = _WaitingScanner()
    config = from_mapping(
        PetasosConfig, {"scanners": {"timeout_seconds": 0.02, "breaker_threshold": 3}}
    )
    pipe = Pipeline([scanner], config=config)
    await pipe.inspect("hello")
    await pipe.inspect("hello")
    before = pipe.scanner_health()[1]
    assert before["consecutive_timeouts"] == 2
    scanner.started.clear()
    task = asyncio.create_task(pipe.inspect("hello"))
    await scanner.started.wait()
    task.cancel()
    result = await task
    assert not result.safe
    assert pipe.scanner_health()[1] == before
