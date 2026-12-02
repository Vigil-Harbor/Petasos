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


def test_recovery_eventually_reaches_roots_among_many_live_owners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import random

    pytest.importorskip("psutil")
    from petasos.scanners.semgrep import roots

    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    # A fixed random stream keeps this actual-directory recovery test repeatable.
    monkeypatch.setattr(roots, "random", random.Random(0), raising=False)
    abandoned = []
    for index in range(220):
        root = tmp_path / f"psg-{index:08d}"
        root.mkdir()
        live = index < 200
        (root / "petasos-owner.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "pid": os.getpid() if live else 2**30,
                    "born": 1,
                    "children": [],
                }
            )
        )
        if not live:
            (root / "source.py").write_text("eval(payload)")
            abandoned.append(root)
    removed = 0
    for _ in range(128):
        removed += recover_roots()
        if not any(root.exists() for root in abandoned):
            break
    assert removed == len(abandoned)
    assert all((tmp_path / f"psg-{index:08d}").exists() for index in range(200))
