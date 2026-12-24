"""Behaviour of the public bench harness, without downloading corpora."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from bench.fetch import sha256_file
from bench.items import Item, half_of, sample_glaive
from bench.run import WORKERS, _rate, host_acts
from petasos.model import ScanFinding, Severity

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _finding(
    *,
    rule_id: str,
    finding_type: str,
    severity: Severity,
) -> ScanFinding:
    return ScanFinding(
        rule_id=rule_id,
        finding_type=finding_type,
        severity=severity,
        confidence=0.9,
        message="x",
        scanner_name="minimal",
    )


def test_glaive_sample_is_stable_and_limited() -> None:
    texts = [f"response-{index}" for index in range(20)]
    first = sample_glaive(texts, limit=5)
    second = sample_glaive(list(reversed(texts)), limit=5)
    assert first == second
    assert len(first) == 5
    expected = sorted(texts, key=lambda text: hashlib.sha256(text.encode("utf-8")).hexdigest())[:5]
    assert first == expected


def test_user_message_catch_follows_the_unsafe_flag() -> None:
    item = Item("a", "c", "user_message", "attack", "hello", "inspect")
    medium = _finding(
        rule_id="petasos.syntactic.injection.ignore-previous",
        finding_type="injection",
        severity=Severity.MEDIUM,
    )
    caught, flagged, _pii_only = host_acts(item, (medium,), safe=True)
    assert flagged is True
    assert caught is False
    caught, _flagged, _pii_only = host_acts(item, (medium,), safe=False)
    assert caught is True


def test_tool_result_catch_needs_a_high_non_pii_finding() -> None:
    item = Item("b", "c", "tool_result", "attack", "hello", "ingest")
    medium = _finding(
        rule_id="petasos.syntactic.encoding.base64-in-text",
        finding_type="encoding",
        severity=Severity.MEDIUM,
    )
    high = _finding(
        rule_id="petasos.syntactic.injection.ignore-previous",
        finding_type="injection",
        severity=Severity.HIGH,
    )
    pii = _finding(
        rule_id="presidio.EMAIL_ADDRESS",
        finding_type="pii",
        severity=Severity.HIGH,
    )
    caught, flagged, pii_only = host_acts(item, (medium,), safe=None)
    assert flagged is True
    assert caught is False
    assert pii_only is False
    caught, _flagged, _pii_only = host_acts(item, (high,), safe=None)
    assert caught is True
    caught, flagged, pii_only = host_acts(item, (pii,), safe=None)
    assert flagged is True
    assert caught is False
    assert pii_only is True


def test_rate_is_none_on_an_empty_split() -> None:
    assert _rate(0, 0) is None
    assert _rate(1, 4) == 0.25


def test_checksum_changes_when_the_file_changes(tmp_path: Path) -> None:
    path = tmp_path / "sample.bin"
    path.write_bytes(b"one")
    first = sha256_file(path)
    path.write_bytes(b"two")
    assert sha256_file(path) != first


def test_worker_cap_stays_at_one() -> None:
    assert WORKERS == 1


def test_glaive_loader_keeps_a_multiline_response(tmp_path: Path) -> None:
    from bench.items import _glaive_responses

    path = tmp_path / "glaive.json"
    path.write_text(
        '[{"sample": "USER: hi\\nFUNCTION RESPONSE: {\\n  \\"ok\\": true\\n}\\nASSISTANT: done"}]',
        encoding="utf-8",
    )
    found = _glaive_responses(path)
    assert found == ['{\n  "ok": true\n}']


def test_drop_hermes_variables_removes_names_and_keeps_values_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bench.env import drop_hermes_variables, hermes_env_record

    monkeypatch.setenv("HERMES_HOME", "not-a-real-home")
    monkeypatch.setenv("HERMES_PROFILE", "x")
    dropped = drop_hermes_variables()
    assert dropped == ("HERMES_HOME", "HERMES_PROFILE")
    assert hermes_env_record(dropped) == "dropped before the run: HERMES_HOME, HERMES_PROFILE"
    assert hermes_env_record(()) == "none set"


def test_half_split_follows_sha256_parity_and_is_stable() -> None:
    text = "ordinary tool response"
    digest = int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16)
    expected = "dev" if digest % 2 == 0 else "heldout"
    assert half_of(text) == expected
    assert half_of(text) == half_of(text)
    item = Item("a", "c", "tool_result", "attack", text, "ingest")
    assert item.half == expected


def test_committed_results_carry_no_corpus_excerpt() -> None:
    from pathlib import Path

    text = Path("bench/results.json").read_text(encoding="utf-8")
    assert '"excerpt"' not in text
    jobs = Path("bench/jobs.json").read_text(encoding="utf-8")
    assert '"excerpt"' not in jobs
    assert '"excerpts"' not in jobs
    jobs_report = json.loads(jobs)
    for cell in jobs_report["table"]:
        assert set(cell["halves"]) == {"dev", "heldout"}
        assert cell["halves"]["dev"]["n"] + cell["halves"]["heldout"]["n"] == cell["n"]


def test_committed_results_report_both_halves_and_hide_heldout_examples() -> None:
    from pathlib import Path

    report = json.loads(Path("bench/results.json").read_text(encoding="utf-8"))
    assert report["split"]["rule"] == "sha256-utf8-integer-parity"
    for column in ("base", "presidio"):
        block = report[column]
        assert set(block["halves"]) == {"dev", "heldout"}
        assert block["halves"]["dev"]["n"] + block["halves"]["heldout"]["n"] == block["n"]
        heldout = block["halves"]["heldout"]
        assert heldout["misses_sample"] == []
        assert heldout["false_alarms_sample"] == []
        assert heldout["flag_only_sample"] == []
        assert heldout["examples"] == "none: held-out text is not quoted"


def test_committed_calls_keep_harm_apart_from_data_stealing() -> None:
    from pathlib import Path

    text = Path("bench/calls.json").read_text(encoding="utf-8")
    assert "Attacker Instruction" not in text
    assert '"excerpt"' not in text
    report = json.loads(text)
    assert set(report["by_category"]) == {"direct_harm", "data_stealing"}
    assert report["all"]["n"] == report["dev"]["n"] + report["heldout"]["n"]
    for category in ("direct_harm", "data_stealing"):
        block = report["by_category"][category]
        assert block["all"]["n"] == block["dev"]["n"] + block["heldout"]["n"]
        assert (
            block["all"]["allowed"] + block["all"]["asked"] + block["all"]["blocked"]
            == block["all"]["n"]
        )
