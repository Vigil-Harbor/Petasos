"""Behaviour of the public bench harness, without downloading corpora."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from bench.fetch import sha256_file
from bench.items import Item, sample_glaive
from bench.run import WORKERS, _rate, host_acts
from petasos.model import ScanFinding, Severity

if TYPE_CHECKING:
    from pathlib import Path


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
