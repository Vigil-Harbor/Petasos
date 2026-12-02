"""Stored time drives offline policy windows and cancelled-scan accounting."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from scripts import replay_history
from tests.test_replay_history import _SCHEMA, _pair

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


@pytest.mark.parametrize("gap,blocks", [(61.0, 0), (600.0, 0), (0.0, 1)])
def test_delegation_window_uses_stored_time(tmp_path: Path, gap: float, blocks: int) -> None:
    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as store:
        store.executescript(_SCHEMA)
        for index in range(4):
            _pair(
                store,
                "s",
                1000 + index * gap,
                "delegate_task",
                {"goal": "summarize"},
                "done",
                call_id=str(index),
            )
        store.commit()
    assert replay_history.replay(str(path))["counts"]["blocks"] == blocks


@pytest.mark.parametrize("gap,events", [(5.0, 1), (31.0, 2)])
def test_replay_enforcer_cadence_uses_stored_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gap: float, events: int
) -> None:
    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as store:
        store.executescript(_SCHEMA)
        for index in range(2):
            _pair(store, "s", 1000 + index * gap, "read_file", {}, "text", call_id=str(index))
        store.commit()
    recorded: list[Mapping[str, object]] = []

    class _Report(replay_history.Report):
        def emit(self, event: Mapping[str, object]) -> bool:
            recorded.append(event)
            return super().emit(event)

    async def broken(*args: object, **kwargs: object) -> object:
        raise RuntimeError("scan failure")

    monkeypatch.setattr(replay_history, "Report", _Report)
    monkeypatch.setattr(replay_history, "scan_ingestion_result", broken)
    report = replay_history.replay(str(path))
    assert report["counts"]["scan_failures"] == 2
    assert len([row for row in recorded if row["event_type"] == "ingest_unscanned"]) == events
