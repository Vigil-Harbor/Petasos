"""Completed detection survives failures in owned source cleanup."""

import asyncio
import hashlib
import os
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from petasos.scanners.semgrep import SemgrepLifecycleOwner, SemgrepScanner
from petasos.scanners.semgrep import roots, runtime as rt
from tests.scanners.semgrep.helpers import require


@pytest.fixture
async def scanner() -> AsyncIterator[SemgrepScanner]:
    engine = os.environ.get("SEMGREP_ENGINE_PATH")
    if not engine:
        pytest.skip("isolated engine required")
    with open(engine, "rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    async with SemgrepLifecycleOwner() as owner:
        scanner = SemgrepScanner(owner=owner, engine_path=engine, engine_sha256=digest)
        await wait_ready(scanner)
        yield scanner


async def wait_ready(scanner: SemgrepScanner) -> None:
    end = time.monotonic() + 8
    while scanner.availability()[1] == "semgrep.probe_pending" and time.monotonic() < end:
        await asyncio.sleep(0.01)
    assert scanner.availability() == (True, None)


async def wait_recovered(scanner: SemgrepScanner) -> None:
    runtime = require(scanner._lease).runtime
    end = time.monotonic() + 5
    while runtime.failed and time.monotonic() < end:
        await asyncio.sleep(0.01)
    assert not runtime.failed
    await wait_ready(scanner)


@pytest.mark.parametrize("stalled", [False, True])
async def test_cleanup_failure_keeps_engine_findings(
    scanner: SemgrepScanner, monkeypatch: pytest.MonkeyPatch, stalled: bool
) -> None:
    original = roots.remove_owned_root
    release = threading.Event()

    def blocked(root: Path) -> None:
        if not release.is_set():
            if stalled:
                assert release.wait(5)
            else:
                raise PermissionError("source root busy")
        original(root)

    monkeypatch.setattr(roots, "remove_owned_root", blocked)
    monkeypatch.setattr(rt.Runtime, "_removal_deadline", lambda self, job, now: now + 0.05)
    try:
        result = await scanner.scan("```python\neval(payload)\n```")
        assert result.error == "semgrep.cleanup_failed"
        assert result.findings
        coverage = require(result.coverage)
        assert coverage.status == "error"
        assert coverage.completed_target_count == 1
        assert all(span.status == "complete" for span in coverage.spans)
    finally:
        release.set()
        await wait_recovered(scanner)


async def test_probe_admission_keeps_the_outstanding_probe(scanner: SemgrepScanner) -> None:
    runtime = require(scanner._lease).runtime

    async def enqueue() -> None:
        with runtime.lock:
            runtime._enqueue_probe()
            current = runtime.probe
            runtime._enqueue_probe()
            assert runtime.probe is current

    try:
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(enqueue(), runtime.loop))
    finally:
        await wait_ready(scanner)


async def test_stale_probe_does_not_publish_availability(scanner: SemgrepScanner) -> None:
    runtime = require(scanner._lease).runtime

    async def finish_stale() -> None:
        stale = rt.Job(None, runtime, None, time.monotonic() - 1, 6)
        with runtime.lock:
            runtime._enqueue_probe()
            current = runtime.probe
            runtime.active.add(stale)
        await runtime._execute(stale)
        assert stale.future.result().error is not None
        assert runtime.probe is current
        assert runtime.availability_error is None

    try:
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(finish_stale(), runtime.loop))
    finally:
        await wait_ready(scanner)
