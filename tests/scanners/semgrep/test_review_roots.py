"""Malformed markers do not prevent recovery of unrelated abandoned roots."""

import json
import os
from pathlib import Path

import pytest

from petasos.scanners.semgrep.roots import recover_roots


def test_nested_marker_does_not_stop_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("psutil")
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    malformed = tmp_path / "psg-nested00"
    malformed.mkdir()
    (malformed / "petasos-owner.json").write_text("[" * 2000 + "0" + "]" * 2000)
    abandoned = tmp_path / "psg-dead0000"
    abandoned.mkdir()
    (abandoned / "petasos-owner.json").write_text(
        json.dumps({"schema": 1, "pid": 2**30, "born": 1, "children": []})
    )
    assert recover_roots() == 1
    assert malformed.exists()
    assert not abandoned.exists()
    assert recover_roots() == 0
    assert os.path.isdir(malformed)
