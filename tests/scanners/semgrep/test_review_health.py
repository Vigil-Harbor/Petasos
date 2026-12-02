"""Every terminal preparation updates its pipeline's health once."""

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from petasos import Pipeline, ScanResult
from petasos.scanners.semgrep import SemgrepLifecycleOwner, SemgrepScanner, adapter
from petasos.scanners.semgrep.runtime import await_job
from tests.scanners.semgrep.helpers import require
from tests.scanners.semgrep.test_review_cleanup import scanner as scanner


def _semgrep_health(pipeline: Pipeline) -> dict[str, Any]:
    # The recorded scan outcome; the public report shows availability first.
    slot = pipeline._semgrep_slot
    assert slot is not None
    return {
        "last_ms": pipeline._last_scan_durations.get(slot),
        "last_error": pipeline._last_scan_errors.get(slot),
    }


@pytest.mark.parametrize("path", ["capacity", "envelope", "closed", "success", "exception"])
async def test_preparation_records_terminal_health_once(
    scanner: SemgrepScanner, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    pipeline = Pipeline([scanner])
    seen: list[ScanResult] = []
    record = pipeline._record_semgrep

    def completed(result: ScanResult) -> None:
        seen.append(result)
        record(result)

    monkeypatch.setattr(pipeline, "_record_semgrep", completed)
    tokens = []
    if path == "capacity":
        tokens = [await scanner.prepare("hello", binding=pipeline) for _ in range(10)]
    elif path == "closed":
        await scanner.aclose()
    elif path == "exception":

        async def broken(text: str) -> bool:
            raise ValueError("projection failed")

        monkeypatch.setattr(adapter, "preflight", broken)
    kwargs: dict[str, Any] = {"segments": ((0, 999),)} if path == "envelope" else {}
    token = require(await pipeline._prepare_semgrep("```python\neval(payload)\n```", **kwargs))
    try:
        assert seen == [token.outcome]
        health = _semgrep_health(pipeline)
        assert health["last_ms"] == token.outcome.duration_ms
        assert health["last_error"] == token.outcome.error
        expected = {
            "capacity": "semgrep.prepared_capacity",
            "envelope": "semgrep.invalid_envelope",
            "closed": "semgrep.lease_closed",
            "success": None,
            "exception": "semgrep.engine_error",
        }
        assert token.outcome.error == expected[path]
        if path == "success":
            assert token.outcome.findings
    finally:
        await token.discard()
        for prepared in tokens:
            await prepared.discard()


async def test_unavailable_projection_queue_deadline_records_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not adapter.supported_platform():
        pytest.skip("the Semgrep scanner cannot be constructed on this platform")
    async with SemgrepLifecycleOwner() as owner:
        scanner = SemgrepScanner(owner=owner)
        pipeline = Pipeline([scanner])
        monkeypatch.setattr(
            adapter, "_UNAVAILABLE_PROJECTION_SLOTS", threading.BoundedSemaphore(0)
        )
        clock = iter([0.0, 10.0])
        monkeypatch.setattr(adapter, "time", SimpleNamespace(monotonic=lambda: next(clock, 10.0)))
        token = require(await pipeline._prepare_semgrep("eval(payload)"))
        assert token.outcome.error == "semgrep.queue_deadline"
        assert _semgrep_health(pipeline)["last_error"] == token.outcome.error
        await token.discard()


async def test_late_job_completion_does_not_record_an_exception_twice(
    scanner: SemgrepScanner, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = await_job
    seen: list[ScanResult] = []
    finished = asyncio.Event()

    async def interrupted(job: Any) -> ScanResult:
        # Raise while a real engine job is still in flight. Its later completion
        # must not deliver a second terminal health event for this preparation.
        async def settle() -> None:
            await original(job)
            finished.set()

        asyncio.create_task(settle())
        raise ValueError("caller wait failed")

    monkeypatch.setattr(adapter, "await_job", interrupted)
    token = await scanner.prepare(
        "```python\neval(payload)\n```", binding=object(), _on_complete=seen.append
    )
    assert token.outcome.error == "semgrep.engine_error"
    await asyncio.wait_for(finished.wait(), 5)
    assert len(seen) == 1
    assert seen[0].error == "semgrep.engine_error"
    await token.discard()


async def test_cancelled_preflight_records_its_terminal_health(
    scanner: SemgrepScanner, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    seen: list[ScanResult] = []

    async def paused(text: str) -> bool:
        entered.set()
        await asyncio.Event().wait()
        return True

    monkeypatch.setattr(adapter, "preflight", paused)
    task = asyncio.create_task(
        scanner.prepare("eval(payload)", binding=object(), _on_complete=seen.append)
    )
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [result.error for result in seen] == ["semgrep.cancelled"]
    assert not require(scanner._lease).tokens
