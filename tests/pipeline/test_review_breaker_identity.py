"""Registration slots isolate scanner health even when display names collide."""

import asyncio

from petasos.config.schema import from_mapping
from petasos.config.sections import PetasosConfig
from petasos.model import Direction, ScanResult
from petasos.pipeline import Pipeline
from petasos.scanners.minimal import MinimalScanner


class _TwinScanner(MinimalScanner):
    @property
    def name(self) -> str:
        return "twin"


class _SlowTwin(_TwinScanner):
    async def scan(
        self, text: str, *, direction: Direction = "inbound", session_id: str | None = None
    ) -> ScanResult:
        await asyncio.sleep(10)
        return await super().scan(text, direction=direction, session_id=session_id)


async def test_same_name_scanners_have_independent_breakers() -> None:
    config = from_mapping(
        PetasosConfig,
        {"fail_mode": "open", "scanners": {"timeout_seconds": 0.01, "breaker_threshold": 1}},
    )
    # The healthy scanner's size rule provides a signal the default scanner lacks.
    pipe = Pipeline([_TwinScanner(max_payload_bytes=8), _SlowTwin()], config=config)
    await pipe.inspect("ordinary prose")
    result = await pipe.inspect("ordinary prose")
    assert not result.safe
    twins = [row for row in pipe.scanner_health() if row["name"] == "twin"]
    assert [row["status"] for row in twins] == ["healthy", "circuit_open"]
    assert [row["consecutive_timeouts"] for row in twins] == [0, 1]
