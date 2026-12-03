"""Source staging uses owned workers without blocking the manager loop."""

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from petasos.scanners.semgrep import SemgrepScanner
from petasos.scanners.semgrep import runtime as rt
from petasos.scanners.semgrep.adapter import supported_platform
from tests.scanners.semgrep.helpers import require
from tests.scanners.semgrep.test_review_cleanup import scanner as scanner

pytestmark = pytest.mark.skipif(not supported_platform(), reason="native scanner platform")


@pytest.mark.parametrize("stage", ["rules", "source", "targets", "marker"])
async def test_staging_keeps_manager_bookkeeping_responsive(
    scanner: SemgrepScanner, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    entered, release, observed = threading.Event(), threading.Event(), threading.Event()
    runtime = require(scanner._lease).runtime
    write_bytes, write_text = Path.write_bytes, Path.write_text

    def stall(path: Path) -> None:
        matches = (
            path.name == "rules.json"
            if stage == "rules"
            else path.suffix == ".source"
            if stage == "source"
            else path.name == ("targets.json" if stage == "targets" else "petasos-owner.json")
        )
        if matches and path.parent.name.startswith("psg-"):
            entered.set()
            assert release.wait(3)

    def bytes_write(path: Path, data: Any) -> int:
        stall(path)
        return write_bytes(path, data)

    def text_write(path: Path, data: str, *args: Any, **kwargs: Any) -> int:
        stall(path)
        return write_text(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_bytes", bytes_write)
    monkeypatch.setattr(Path, "write_text", text_write)
    task = asyncio.create_task(scanner.scan("```python\neval(payload)\n```"))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        runtime.loop.call_soon_threadsafe(observed.set)
        assert await asyncio.to_thread(observed.wait, 0.5)
    finally:
        release.set()
        result = await task
    assert result.error is None
    assert result.findings


async def test_cancelled_staging_retains_root_until_the_write_settles(
    scanner: SemgrepScanner, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release = threading.Event(), threading.Event()
    write = Path.write_bytes
    staged: list[Path] = []
    runtime = require(scanner._lease).runtime
    monkeypatch.setattr(rt, "_RECOVERIES", 0)

    def blocked(path: Path, data: Any) -> int:
        if path.suffix == ".source":
            staged.append(path.parent)
            entered.set()
            assert release.wait(8)
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", blocked)
    task = asyncio.create_task(scanner.scan("```python\neval(payload)\n```"))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        with runtime.lock:
            job = next(iter(runtime.active))
        runtime.cancel(job)
        done, _ = await asyncio.wait({task}, timeout=3)
        assert task in done
        assert task.result().error == "semgrep.cleanup_failed"
        assert job in runtime.retained
        assert staged[0].is_dir()
        assert job.cpu_failure is not None and not job.cpu_failure.future.done()
        closed = await scanner.aclose(deadline=time.monotonic() + 0.1)
        assert closed.status == "failed"
        assert closed.jobs == closed.source_roots == 1
    finally:
        release.set()
        await task
        end = time.monotonic() + 3
        while runtime.failed and time.monotonic() < end:
            await asyncio.sleep(0.01)
        assert not runtime.failed
    assert not staged[0].exists()
    assert (await scanner.aclose()).status == "closed"
