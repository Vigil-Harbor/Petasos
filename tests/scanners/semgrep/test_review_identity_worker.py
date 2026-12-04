"""Identity verification cannot retain native resources it never created."""

import asyncio
import threading
import time
from pathlib import Path

import pytest

from petasos.scanners.semgrep import SemgrepLifecycleOwner, SemgrepScanner
from petasos.scanners.semgrep import runtime as rt
from petasos.scanners.semgrep.adapter import supported_platform
from tests.scanners.semgrep.helpers import require

pytestmark = pytest.mark.skipif(not supported_platform(), reason="native scanner platform")


@pytest.mark.parametrize("failure", [ValueError, RuntimeError, FileNotFoundError])
async def test_finished_failed_identity_worker_releases_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: type[Exception]
) -> None:
    pytest.importorskip("psutil")
    entered, release = threading.Event(), threading.Event()

    def verify(runtime: rt.Runtime) -> None:
        entered.set()
        assert release.wait(10)
        raise failure("semgrep.engine_integrity")

    def no_probe(runtime: rt.Runtime) -> None:
        runtime.availability_error = None

    monkeypatch.setattr(rt.Runtime, "_enqueue_probe", no_probe)
    monkeypatch.setattr(rt.Runtime, "_verify_identity", verify)
    monkeypatch.setattr(rt, "_RECOVERIES", 0)
    owner = await SemgrepLifecycleOwner().__aenter__()
    scanner = SemgrepScanner(
        owner=owner, engine_path=str(tmp_path / "engine"), engine_sha256="a" * 64
    )
    runtime = require(scanner._lease).runtime
    task = asyncio.create_task(scanner.scan("```python\neval(payload)\n```"))
    try:
        end = time.monotonic() + 3
        while not entered.is_set() and time.monotonic() < end:
            await asyncio.sleep(0.005)
        assert entered.is_set()
        with runtime.lock:
            job = next(iter(runtime.active))
        runtime.cancel(job)
        assert (await task).error == "semgrep.cleanup_failed"
        assert job in runtime.retained
        assert job.root is None and job.child is None
        release.set()
        end = time.monotonic() + 3
        while runtime.failed and time.monotonic() < end:
            await asyncio.sleep(0.01)
        assert not runtime.failed
        assert job not in runtime.retained
        result = await owner.aclose()
        assert result.status == "closed", result
        assert result.jobs == result.children == result.source_roots == result.manager_threads == 0
        assert not runtime.thread.is_alive()
    finally:
        release.set()
        await task
        # Test teardown must also stop the manager when exercising the broken path.
        if runtime.thread.is_alive():
            for retained in tuple(runtime.retained):
                runtime._release_retained(retained)
            runtime.failed = False
            await owner.aclose()
