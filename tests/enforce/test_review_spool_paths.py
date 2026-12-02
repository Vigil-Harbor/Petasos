"""Lexically equivalent record paths share signing keys."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from petasos.enforce.events import (
    emit_enforcement_event,
    set_spool_key,
    verification_key,
    verify_event,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("relative_first", [True, False])
def test_relative_and_absolute_record_paths_share_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative_first: bool
) -> None:
    monkeypatch.chdir(tmp_path)
    absolute = str(tmp_path / "records.jsonl")
    relative = "./records.jsonl"
    key_path, write_path = (relative, absolute) if relative_first else (absolute, relative)
    set_spool_key(b"test-record-key", path=key_path)
    try:
        assert emit_enforcement_event({"event_type": "block"}, path=write_path)
        row = json.loads((tmp_path / "records.jsonl").read_text())
        assert verify_event(row, verification_key(b"test-record-key"))
    finally:
        set_spool_key(None, path=key_path)


def test_symlink_paths_keep_separate_key_slots(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    first = str(real / "records.jsonl")
    second = str(alias / "records.jsonl")
    set_spool_key(b"first-key", path=first)
    set_spool_key(b"second-key", path=second)
    try:
        assert emit_enforcement_event({"event_type": "block"}, path=first)
        row = json.loads((real / "records.jsonl").read_text())
        assert verify_event(row, verification_key(b"first-key"))
        assert not verify_event(row, verification_key(b"second-key"))
    finally:
        set_spool_key(None, path=first)
        set_spool_key(None, path=second)
