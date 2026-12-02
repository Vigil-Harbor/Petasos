"""Stored time drives offline policy windows and cancelled-scan accounting."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Any

import pytest

from petasos.enforce import Enforcer, ToolCall
from petasos.pipeline import Pipeline
from scripts import replay_history
from tests.hermes.test_review_result_deadline import _SlowScanner
from tests.test_replay_history import _SCHEMA, _pair

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("advance", [False, True])
async def test_cancelled_ingestion_is_counted_once_and_reraised(advance: bool) -> None:
    report = replay_history.Report(all_findings=False)
    report.current = {"message_id": 1, "phase": "result", "tool": "read_file"}
    pipeline = Pipeline(scanners=(_SlowScanner(),))
    task = asyncio.create_task(report.ingestion(pipeline, "ordinary text"))
    await asyncio.sleep(0.01)
    if advance:
        report.current = {"message_id": 2, "phase": "result", "tool": "read_file"}
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert report.counts["scan_failures"] == 1
    report.current = {"message_id": 1, "phase": "result", "tool": "read_file"}
    report.emit({"event_type": "ingest_unscanned"})
    assert report.counts["scan_failures"] == 1


def test_two_cancelled_results_in_one_cadence_count_as_two_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as store:
        store.executescript(_SCHEMA)
        for index in range(2):
            _pair(store, "s", 1000, "read_file", {}, "text", call_id=str(index))
        store.commit()

    class _ShortScans(Enforcer):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs, scanners=(_SlowScanner(),))

        def tool_result(
            self, call: ToolCall, result: object, *, timeout: float | None = None
        ) -> str | None:
            return super().tool_result(call, result, timeout=0.05)

    monkeypatch.setattr(replay_history, "Enforcer", _ShortScans)
    report = replay_history.replay(str(path))
    assert report["counts"]["results_skipped"] == 2
    assert report["counts"]["scan_failures"] == 2
