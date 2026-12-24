"""The event loops an enforcer owns.

Evaluation and tool-result scans run on separate loops so a slow result scan
cannot hold up the next tool call. A command read without the guard has a loop of
its own, so one that does not end cannot hold up the built-in scan. Pipeline
access is serialised by the inspect lock. ``close`` stops the loops and is safe to call twice.

A tool call has one deadline, a time on ``time.monotonic``. The start of a loop, the
wait behind an earlier call and the check itself are all measured against it.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import threading
import time
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

_T = TypeVar("_T")


async def _unless_late(coro: Coroutine[Any, Any, _T], until: float, began: threading.Event) -> _T:
    try:
        # A call that was given up on while another held the loop is cancelled here,
        # and not checked for nobody.
        await asyncio.sleep(0)
        if time.monotonic() >= until:
            raise TimeoutError
        began.set()
        return await coro
    finally:
        coro.close()


class AsyncBridge:
    """Background loops for one enforcer. Not shared with another enforcer."""

    def __init__(self) -> None:
        self.inspect = threading.Lock()
        self._eval_loop: asyncio.AbstractEventLoop | None = None
        self._eval_thread: threading.Thread | None = None
        self._eval_ready = threading.Event()
        self._ingest_loop: asyncio.AbstractEventLoop | None = None
        self._ingest_thread: threading.Thread | None = None
        self._ingest_ready = threading.Event()
        self._ingest_lock: asyncio.Lock | None = None
        self._reading_loop: asyncio.AbstractEventLoop | None = None
        self._reading_thread: threading.Thread | None = None
        self._reading_ready = threading.Event()
        self._closed = False
        self._lock = threading.Lock()
        self._pending: set[concurrent.futures.Future[Any]] = set()

    def run(self, coro: Coroutine[Any, Any, _T], until: float, began: threading.Event) -> _T:
        """Run ``coro`` on the evaluation loop, or raise ``TimeoutError`` at ``until``.

        ``began`` stays clear only when an earlier call was in the way until then. A
        result that is ready after ``until`` is not returned.
        """
        return self._run_by(self._ensure_eval, coro, until, began)

    def run_ingest(self, coro: Coroutine[Any, Any, _T], timeout: float) -> _T:
        """Run a result scan with a caller-side deadline, even if its loop stops."""
        try:
            loop = self._ensure_ingest()
        except Exception:
            coro.close()
            raise
        return self._submit(coro, loop, timeout)

    def run_reading(
        self, coro: Coroutine[Any, Any, _T], until: float, began: threading.Event
    ) -> _T:
        """Read one command as ``run`` does, apart from the evaluation loop."""
        return self._run_by(self._ensure_reading, coro, until, began)

    def _run_by(
        self,
        ensure: Callable[[float], asyncio.AbstractEventLoop],
        coro: Coroutine[Any, Any, _T],
        until: float,
        began: threading.Event,
    ) -> _T:
        try:
            loop = ensure(until)
            left = until - time.monotonic()
            if left <= 0:
                raise TimeoutError
        except Exception as exc:
            coro.close()
            if isinstance(exc, TimeoutError):
                began.set()  # The loop was late. No other call was in the way.
            raise
        result = self._submit(coro, loop, left, (until, began))
        if time.monotonic() > until:
            raise TimeoutError
        return result

    def _submit(
        self,
        coro: Coroutine[Any, Any, _T],
        loop: asyncio.AbstractEventLoop,
        timeout: float,
        deadline: tuple[float, threading.Event] | None = None,
    ) -> _T:
        # Submission and close are ordered: shutdown cannot miss a future that
        # has been handed to its loop but has not yet started running there.
        with self._lock:
            if self._closed or loop.is_closed():
                coro.close()
                raise RuntimeError("enforcer is closed")
            work = coro if deadline is None else _unless_late(coro, *deadline)
            future = asyncio.run_coroutine_threadsafe(work, loop)
            self._pending.add(future)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise
        finally:
            with self._lock:
                self._pending.discard(future)

    def close(self) -> None:
        """Stop the loops. A second call does nothing."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            pending = tuple(self._pending)
            pairs = (
                (self._eval_loop, self._eval_thread),
                (self._ingest_loop, self._ingest_thread),
                (self._reading_loop, self._reading_thread),
            )
        for future in pending:
            future.cancel()
        for loop, thread in pairs:
            if loop is not None and not loop.is_closed():
                # Queue the stop even before run_forever starts. The loop may
                # also finish between the closed check and this submission.
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(loop.stop)
            if (
                thread is not None
                and thread.is_alive()
                and thread is not threading.current_thread()
            ):
                thread.join(timeout=1.0)

    def _ensure_eval(self, until: float) -> asyncio.AbstractEventLoop:
        return self._ensure(
            "eval",
            self._eval_ready,
            "_eval_thread",
            "_eval_loop",
            "petasos-async",
            until=until,
        )

    def _ensure_reading(self, until: float) -> asyncio.AbstractEventLoop:
        return self._ensure(
            "reading",
            self._reading_ready,
            "_reading_thread",
            "_reading_loop",
            "petasos-reading",
            until=until,
        )

    def _ensure_ingest(self) -> asyncio.AbstractEventLoop:
        return self._ensure(
            "ingest",
            self._ingest_ready,
            "_ingest_thread",
            "_ingest_loop",
            "petasos-ingest",
            ingest=True,
        )

    def _ensure(
        self,
        label: str,
        ready: threading.Event,
        thread_attr: str,
        loop_attr: str,
        thread_name: str,
        *,
        ingest: bool = False,
        until: float | None = None,
    ) -> asyncio.AbstractEventLoop:
        """Start the named loop once. Other callers wait for the same start."""
        with self._lock:
            if self._closed:
                raise RuntimeError("enforcer is closed")
            thread = getattr(self, thread_attr)
            if thread is None or not thread.is_alive():
                ready.clear()
                setattr(self, loop_attr, None)

                def _target() -> None:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    with self._lock:
                        if self._closed:
                            loop.close()
                            ready.set()
                            return
                        if ingest:
                            self._ingest_lock = asyncio.Lock()
                        setattr(self, loop_attr, loop)
                        ready.set()
                    try:
                        loop.run_forever()
                    finally:
                        tasks = asyncio.all_tasks(loop)
                        for task in tasks:
                            task.cancel()
                        if tasks:
                            loop.run_until_complete(asyncio.wait(tasks, timeout=0.5))
                        loop.close()

                started = threading.Thread(target=_target, name=thread_name, daemon=True)
                setattr(self, thread_attr, started)
                started.start()
        left = 5.0 if until is None else until - time.monotonic()
        if not ready.wait(min(5.0, max(0.0, left))):
            if left <= 5.0 and until is not None:
                raise TimeoutError
            raise RuntimeError(f"{label} loop did not start")
        loop = getattr(self, loop_attr)
        if not isinstance(loop, asyncio.AbstractEventLoop):
            raise RuntimeError(f"{label} loop did not start")
        return loop

    @property
    def ingest_lock(self) -> asyncio.Lock | None:
        """The lock the result scan holds while it inspects. ``None`` before the loop starts."""
        return self._ingest_lock
