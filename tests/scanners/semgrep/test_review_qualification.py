"""Corrupt packaged advisory evidence does not prevent scanner construction."""

import hashlib
import json
from pathlib import Path

import pytest

from petasos.scanners.semgrep import SemgrepScanner
from petasos.scanners.semgrep import qualification as q
from petasos.scanners.semgrep.engine import ENGINE_VERSION
from tests.scanners.semgrep.test_review_cleanup import scanner as scanner


@pytest.mark.parametrize("corruption", ["large_integer", "deep_json"])
async def test_corrupt_qualification_uses_the_fallback_at_construction(
    scanner: SemgrepScanner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, corruption: str
) -> None:
    path = tmp_path / "qualification.json"
    row = {
        "platform": q.platform_key(),
        "engine_version": ENGINE_VERSION,
        "engine_sha256": scanner.settings.digest,
        "rules_sha256": hashlib.sha256(q._RULES.read_bytes()).hexdigest(),
        "workload": "eight_outstanding_three_profiles_16k_64k_v3",
        "qualified": True,
        "hardware": {"cpu": "reference"},
        "loaded_p95_seconds": 10**400,
    }
    path.write_text(
        "[" * 2000 + "0" + "]" * 2000
        if corruption == "deep_json"
        else json.dumps({"schema_version": 1, "measurements": [row]})
    )
    monkeypatch.setattr(q, "_MANIFEST", path)
    built = SemgrepScanner(
        owner=scanner._owner,
        engine_path=scanner.settings.engine,
        engine_sha256=scanner.settings.digest,
        request_timeout_seconds=7,
    )
    assert "unqualified_fallback" in (built.qualification_warning or "")
    assert "reference_p95_seconds=8.000" in (built.qualification_warning or "")
    assert built.availability() == (True, None)
