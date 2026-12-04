"""A spawned child remains owned when configuring its pipes fails."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from petasos.scanners.semgrep import process

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX pipe setup")


@pytest.mark.parametrize("cleanup_blocked", [False, True])
async def test_pipe_setup_failure_terminates_or_retains_spawned_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cleanup_blocked: bool
) -> None:
    pytest.importorskip("psutil")
    spawned: list[subprocess.Popen[bytes]] = []
    original = subprocess.Popen

    def spawn(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        child = original(*args, **kwargs)
        spawned.append(child)
        return child

    def refuse(fd: int, blocking: bool) -> None:
        raise OSError("pipe setup failed")

    retained: process.CleanupFailure | None = None
    surfaced = False
    try:
        with monkeypatch.context() as patch:
            patch.setattr(subprocess, "Popen", spawn)
            patch.setattr(os, "set_blocking", refuse)
            if cleanup_blocked:
                patch.setattr(process._PosixChild, "cleaned", lambda self: False)
            try:
                await process.run_process(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    tmp_path,
                    time.monotonic() + 8,
                    threading.Event(),
                )
            except process.CleanupFailure as exc:
                retained = exc
            except OSError as exc:
                assert str(exc) == "pipe setup failed"
                surfaced = True
        assert spawned
        child = spawned[0]
        if cleanup_blocked:
            assert retained is not None
            assert retained.child.pid == child.pid
        else:
            # The setup failure reaches the caller; a normal return would hide it.
            assert surfaced
            assert retained is None
            assert child.poll() is not None
            assert child.stdout is not None and child.stdout.closed
            assert child.stderr is not None and child.stderr.closed
    finally:
        if spawned:
            child = spawned[0]
            if retained is not None:
                retained.child.terminate(force=True)
                end = time.monotonic() + 2
                while not retained.child.cleaned() and time.monotonic() < end:
                    time.sleep(0.005)
                retained.child.close()
            else:
                child.kill()
                child.wait(timeout=2)
                if child.stdout is not None:
                    child.stdout.close()
                if child.stderr is not None:
                    child.stderr.close()
