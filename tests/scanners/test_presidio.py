"""Pin personal-information findings, anonymization and optional-backend errors."""

from __future__ import annotations

import asyncio
import os
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from petasos.model import (
    Position,
    ScanFinding,
    Scanner,
    Severity,
)
from petasos.scanners import presidio
from petasos.scanners.presidio import (
    _SEVERITY_MAP,
    PresidioScanner,
    _make_hmac_operator_class,
    _recover_entity_type,
    anonymize,
)

_presidio_available = True
try:
    import presidio_analyzer  # noqa: F401
    import presidio_anonymizer  # noqa: F401
except ImportError:
    _presidio_available = False

_spacy_model_available = False
if _presidio_available:
    try:
        import spacy

        from petasos.scanners.presidio_model import prepared_model

        spacy.load(prepared_model() or "en_core_web_lg")
        _spacy_model_available = True
    except (ImportError, OSError):
        pass

requires_presidio_libs = pytest.mark.skipif(
    not _presidio_available,
    reason="presidio-analyzer + presidio-anonymizer required",
)

requires_presidio = pytest.mark.skipif(
    not (_presidio_available and _spacy_model_available),
    reason="presidio + spaCy model required",
)

_BLOCKED_PRESIDIO_MODULES: dict[str, None] = {
    "presidio_analyzer": None,
    "presidio_anonymizer": None,
}


class TestAvailabilityProbe:
    """Pin Availability Probe."""

    def test_unavailable_when_blocked(self) -> None:
        scanner = PresidioScanner()
        with patch.dict("sys.modules", _BLOCKED_PRESIDIO_MODULES):
            avail, reason, _cause = scanner.availability()
        assert avail is False
        assert reason is not None
        assert "pip install" in reason

    @pytest.mark.usefixtures("nothing_shared")
    def test_terminal_error_returns_unavailable(self) -> None:
        scanner = PresidioScanner()
        scanner._load_error = RuntimeError("broken")
        scanner._load_error_retryable = False
        avail, reason, _cause = scanner.availability()
        assert avail is False
        assert reason is not None
        assert "broken" in reason


@pytest.fixture
def nothing_shared(monkeypatch: pytest.MonkeyPatch) -> None:
    """No other scanner has loaded the analyzer, so a planted load failure stands."""
    monkeypatch.setattr(presidio, "_SHARED", None)


async def test_cold_load_does_not_block_timeout_or_analyze_cancelled_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scanner = PresidioScanner()
    entered = threading.Event()
    release = threading.Event()
    loaded = threading.Event()
    seen: list[str] = []

    def load() -> None:
        entered.set()
        assert release.wait(3)
        scanner._loaded = True
        loaded.set()

    def analyze(text: str, entities: list[str] | None = None) -> list[ScanFinding]:
        seen.append(text)
        return []

    monkeypatch.setattr(scanner, "_do_load", load)
    monkeypatch.setattr(scanner, "_scan_sync", analyze)
    try:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(scanner.scan("abandoned"), timeout=0.05)
        assert entered.is_set()
    finally:
        release.set()
    assert await asyncio.to_thread(loaded.wait, 5)
    assert (await scanner.scan("next caller")).error is None
    assert seen == ["next caller"]


class _Held:
    """Analyses that wait until let go, so a test decides what is running."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.release = threading.Event()
        self.seen: list[str] = []

    def scanner(self) -> PresidioScanner:
        made = PresidioScanner()
        made._loaded = True

        def analyze(text: str, entities: list[str] | None = None) -> list[ScanFinding]:
            self.seen.append(text)
            assert text.startswith("quick") or self.release.wait(10)
            return []

        self._monkeypatch.setattr(made, "_scan_sync", analyze)
        return made

    async def started(self, count: int) -> None:
        while len(self.seen) < count:
            await asyncio.sleep(0.01)


async def test_a_busy_scanner_holds_up_neither_another_nor_its_own_short_texts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = _Held(monkeypatch)
    busy, other = held.scanner(), held.scanner()
    long = "x" * (presidio._LONG_TEXT + 1)
    try:
        running = [asyncio.create_task(busy.scan(f"{long}{i}")) for i in range(3)]
        await held.started(presidio._SLOTS)
        # Each would time out here if it waited for the long texts to finish.
        for scanner in (other, busy):
            quick = await asyncio.wait_for(scanner.scan("quick"), timeout=5)
            assert quick.error is None
        other_long = asyncio.create_task(other.scan(long))
        await asyncio.wait_for(held.started(presidio._SLOTS + 3), timeout=5)
        assert held.seen[-1] == long
    finally:
        held.release.set()
    results = await asyncio.gather(*running, other_long)
    assert [r.error for r in results] == [None] * 4


async def test_a_scan_that_gave_up_frees_its_slot_and_is_not_analyzed_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = _Held(monkeypatch)
    scanner = held.scanner()
    try:
        running = [asyncio.create_task(scanner.scan(f"running {i}")) for i in range(2)]
        await held.started(2)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(scanner.scan("gave up waiting"), timeout=0.1)
        # Nothing can stop the analysis itself, but nobody waits behind it.
        running[0].cancel()
        after = await asyncio.wait_for(scanner.scan("quick"), timeout=5)
        assert after.error is None
    finally:
        held.release.set()
    assert (await running[1]).error is None
    assert (await scanner.scan("quick last")).error is None
    assert sorted(held.seen) == ["quick", "quick last", "running 0", "running 1"]


class TestSeverityMapping:
    def test_critical_entities(self) -> None:
        for et in ("CREDIT_CARD", "IBAN_CODE", "US_SSN", "US_BANK_NUMBER", "CRYPTO"):
            assert _SEVERITY_MAP[et] == Severity.CRITICAL

    def test_high_entities(self) -> None:
        for et in (
            "EMAIL_ADDRESS",
            "PHONE_NUMBER",
            "US_DRIVER_LICENSE",
            "US_PASSPORT",
            "IP_ADDRESS",
        ):
            assert _SEVERITY_MAP[et] == Severity.HIGH

    def test_medium_entities(self) -> None:
        for et in ("PERSON", "LOCATION", "DATE_TIME", "NRP"):
            assert _SEVERITY_MAP[et] == Severity.MEDIUM

    def test_unknown_defaults_to_low(self) -> None:
        assert _SEVERITY_MAP.get("SOME_UNKNOWN_TYPE", Severity.LOW) == Severity.LOW


class TestEntityTypeRecovery:
    def test_presidio_prefix(self) -> None:
        assert _recover_entity_type("petasos.presidio.person") == "PERSON"

    def test_presidio_prefix_with_hyphen(self) -> None:
        assert _recover_entity_type("petasos.presidio.us-ssn") == "US_SSN"

    def test_non_presidio_rule(self) -> None:
        assert (
            _recover_entity_type("petasos.syntactic.injection.role-switch-capability")
            == "ROLE_SWITCH_CAPABILITY"
        )

    def test_simple_dotted(self) -> None:
        assert _recover_entity_type("scanner.email_address") == "EMAIL_ADDRESS"


class TestScannerProtocol:
    def test_satisfies_protocol(self) -> None:
        scanner = PresidioScanner()
        assert isinstance(scanner, Scanner)

    def test_name_property(self) -> None:
        scanner = PresidioScanner()
        assert scanner.name == "presidio"


class TestLazyLoadFailure:
    async def test_import_error_returns_errored_result(self) -> None:
        presidio._reset_for_tests()
        scanner = PresidioScanner()
        with patch.dict("sys.modules", {"presidio_analyzer": None}):
            result = await scanner.scan("test")
            assert result.error is not None
            assert "presidio not installed" in result.error
            assert result.findings == ()

    async def test_spacy_model_missing(self) -> None:
        scanner = PresidioScanner()

        scanner._load_error = None
        scanner._loaded = False
        err = OSError("Can't find model 'en_core_web_lg'")
        with patch.object(scanner, "_ensure_loaded", side_effect=err):
            result = await scanner.scan("test")
            assert result.error is not None
            assert "spaCy model" in result.error
            assert result.findings == ()

    async def test_backend_exception_during_analyze(self) -> None:
        scanner = PresidioScanner()
        scanner._loaded = True
        scanner._analyzer = type(
            "MockAnalyzer",
            (),
            {"analyze": lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom"))},
        )()
        result = await scanner.scan("test")
        assert result.error is not None
        assert result.findings == ()


def _make_finding(
    rule_id: str,
    start: int,
    end: int,
    confidence: float = 0.9,
    matched_text: str | None = None,
) -> ScanFinding:
    return ScanFinding(
        rule_id=rule_id,
        finding_type="pii",
        severity=Severity.HIGH,
        confidence=confidence,
        message="test",
        scanner_name="presidio",
        position=Position(start=start, end=end),
        matched_text=matched_text,
    )


class TestAnonymizeEmptyInputs:
    def test_empty_findings_returns_original(self) -> None:
        assert anonymize("Hello world", []) == "Hello world"

    def test_empty_text_returns_empty(self) -> None:
        assert anonymize("", []) == ""

    def test_all_unpositioned_findings_returns_original(self) -> None:
        finding = ScanFinding(
            rule_id="petasos.presidio.person",
            finding_type="pii",
            severity=Severity.MEDIUM,
            confidence=0.9,
            message="test",
            scanner_name="presidio",
            position=None,
            matched_text="John",
        )
        assert anonymize("John is here", [finding]) == "John is here"


@requires_presidio_libs
class TestAnonymizeRedact:
    def test_single_entity_redacted(self) -> None:
        text = "Call John Smith please"
        finding = _make_finding("petasos.presidio.person", 5, 15, matched_text="John Smith")
        result = anonymize(text, [finding], mode="redact")
        assert "<PERSON>" in result
        assert "John Smith" not in result

    def test_multiple_entity_types(self) -> None:
        text = "Email john@example.com or call 555-1234"
        f1 = _make_finding(
            "petasos.presidio.email_address", 6, 22, matched_text="john@example.com"
        )
        f2 = _make_finding("petasos.presidio.phone_number", 31, 39, matched_text="555-1234")
        result = anonymize(text, [f1, f2], mode="redact")
        assert "<EMAIL_ADDRESS>" in result
        assert "<PHONE_NUMBER>" in result


class TestAnonymizeReplace:
    def test_counter_based_labels(self) -> None:
        text = "John and Jane are friends"
        f1 = _make_finding("petasos.presidio.person", 0, 4, matched_text="John")
        f2 = _make_finding("petasos.presidio.person", 9, 13, matched_text="Jane")
        result = anonymize(text, [f1, f2], mode="replace")
        assert "<PERSON_1>" in result
        assert "<PERSON_2>" in result
        assert "John" not in result
        assert "Jane" not in result

    def test_counter_resets_across_calls(self) -> None:
        text = "John is here"
        finding = _make_finding("petasos.presidio.person", 0, 4, matched_text="John")
        r1 = anonymize(text, [finding], mode="replace")
        r2 = anonymize(text, [finding], mode="replace")
        assert r1 == r2


@requires_presidio_libs
class TestAnonymizeHash:
    def test_hmac_deterministic(self) -> None:
        text = "John Smith lives here"
        finding = _make_finding("petasos.presidio.person", 0, 10, matched_text="John Smith")
        r1 = anonymize(text, [finding], mode="hash", hash_key="secret")
        r2 = anonymize(text, [finding], mode="hash", hash_key="secret")
        assert r1 == r2
        assert "John Smith" not in r1

    def test_different_keys_produce_different_hashes(self) -> None:
        text = "John Smith lives here"
        finding = _make_finding("petasos.presidio.person", 0, 10, matched_text="John Smith")
        r1 = anonymize(text, [finding], mode="hash", hash_key="key1")
        r2 = anonymize(text, [finding], mode="hash", hash_key="key2")
        assert r1 != r2

    def test_hash_without_key_raises(self) -> None:
        text = "John Smith lives here"
        finding = _make_finding("petasos.presidio.person", 0, 10, matched_text="John Smith")
        with pytest.raises(ValueError, match="hash_key"):
            anonymize(text, [finding], mode="hash")

    def test_hash_mode_rejects_empty_key(self) -> None:
        text = "John Smith lives here"
        finding = _make_finding("petasos.presidio.person", 0, 10, matched_text="John Smith")
        with pytest.raises(ValueError, match="hash_key"):
            anonymize(text, [finding], mode="hash", hash_key="")

    def test_hash_mode_with_valid_key_works(self) -> None:
        text = "John Smith lives here"
        finding = _make_finding("petasos.presidio.person", 0, 10, matched_text="John Smith")
        result = anonymize(text, [finding], mode="hash", hash_key="secret")
        assert "John Smith" not in result

    def test_hmac_operator_rejects_empty_key(self) -> None:
        cls = _make_hmac_operator_class()
        op = cls()
        with pytest.raises(ValueError, match="non-empty"):
            op.validate({"hmac_key": ""})

    def test_hmac_operator_rejects_missing_key(self) -> None:
        cls = _make_hmac_operator_class()
        op = cls()
        with pytest.raises(ValueError):
            op.validate({})

    def test_redact_mode_ignores_hash_key(self) -> None:
        text = "John Smith lives here"
        finding = _make_finding("petasos.presidio.person", 0, 10, matched_text="John Smith")
        result = anonymize(text, [finding], mode="redact", hash_key=None)
        assert "John Smith" not in result
        assert "<PERSON>" in result


class TestAnonymizeMask:
    def test_mask_hides_leading(self) -> None:
        text = "SSN 123-45-6789"
        finding = _make_finding("petasos.presidio.us_ssn", 4, 15, matched_text="123-45-6789")
        result = anonymize(text, [finding], mode="mask")
        assert "123-45-6789" not in result
        assert "6789" in result
        assert "*" in result

    def test_mask_short_value_fully_masked(self) -> None:
        text = "Age 25 here"
        finding = _make_finding("petasos.presidio.date_time", 4, 6, matched_text="25")
        result = anonymize(text, [finding], mode="mask")
        assert result == "Age ** here"

    def test_mask_matched_text_none_fallback(self) -> None:
        text = "SSN 123-45-6789"
        finding = _make_finding("petasos.presidio.us_ssn", 4, 15, matched_text=None)
        result = anonymize(text, [finding], mode="mask")
        assert "123-45-6789" not in result
        assert "6789" in result


class TestAnonymizeOverlap:
    def test_overlapping_manual_path_deduplicates(self) -> None:
        text = "John Smith Jr is here"
        f1 = _make_finding(
            "petasos.presidio.person", 0, 10, confidence=0.9, matched_text="John Smith"
        )
        f2 = _make_finding(
            "petasos.presidio.person", 5, 18, confidence=0.85, matched_text="Smith Jr is"
        )
        result = anonymize(text, [f1, f2], mode="replace")
        assert result.count("<PERSON_") == 1

    def test_overlapping_higher_confidence_wins(self) -> None:
        text = "John Smith Jr is here"
        f1 = _make_finding(
            "petasos.presidio.person", 0, 10, confidence=0.7, matched_text="John Smith"
        )
        f2 = _make_finding(
            "petasos.presidio.person", 5, 18, confidence=0.95, matched_text="Smith Jr is"
        )
        result = anonymize(text, [f1, f2], mode="replace")
        assert "<PERSON_1>" in result
        assert "John " in result


class TestAnonymizeUnsortedFindings:
    def test_reverse_order_input_handled(self) -> None:
        text = "John and Jane"
        f1 = _make_finding("petasos.presidio.person", 9, 13, matched_text="Jane")
        f2 = _make_finding("petasos.presidio.person", 0, 4, matched_text="John")
        result = anonymize(text, [f2, f1], mode="replace")
        assert "<PERSON_1>" in result
        assert "<PERSON_2>" in result


@requires_presidio_libs
class TestAnonymizeMixedPositioned:
    def test_unpositioned_findings_skipped(self) -> None:
        text = "John is at john@test.com"
        positioned = _make_finding("petasos.presidio.person", 0, 4, matched_text="John")
        unpositioned = ScanFinding(
            rule_id="petasos.syntactic.injection.ignore-previous",
            finding_type="injection",
            severity=Severity.HIGH,
            confidence=1.0,
            message="test",
            scanner_name="minimal",
            position=None,
            matched_text=None,
        )
        result = anonymize(text, [positioned, unpositioned], mode="redact")
        assert "<PERSON>" in result
        assert "john@test.com" in result


@requires_presidio
class TestPresidioScannerIntegration:
    @pytest.fixture
    def scanner(self) -> PresidioScanner:
        return PresidioScanner()

    def test_detect_email(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan("Contact us at john@example.com for details"))
        assert result.error is None
        assert len(result.findings) > 0
        emails = [f for f in result.findings if "email" in f.rule_id]
        assert len(emails) > 0
        f = emails[0]
        assert f.position is not None
        assert f.matched_text == "john@example.com"

    def test_detect_phone(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan("Call me at 555-123-4567"))
        assert result.error is None
        phone_findings = [f for f in result.findings if "phone" in f.rule_id]
        assert len(phone_findings) > 0

    def test_detect_person(self) -> None:
        scanner = PresidioScanner(entities=["PERSON"])
        result = asyncio.run(scanner.scan("My name is John Smith and I live in New York"))
        assert result.error is None
        persons = [f for f in result.findings if "person" in f.rule_id]
        assert len(persons) > 0

    def test_detect_credit_card(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan("My credit card is 4111-1111-1111-1111"))
        assert result.error is None
        cc = [f for f in result.findings if "credit_card" in f.rule_id]
        assert len(cc) > 0
        assert cc[0].severity == Severity.CRITICAL

    def test_no_pii_clean(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan("The weather is nice today"))
        assert result.error is None
        assert len(result.findings) == 0

    def test_empty_text(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan(""))
        assert result.error is None
        assert len(result.findings) == 0

    def test_position_accuracy(self, scanner: PresidioScanner) -> None:
        text = "Email john@example.com now"
        result = asyncio.run(scanner.scan(text))
        for f in result.findings:
            if f.position is not None and f.matched_text is not None:
                assert text[f.position.start : f.position.end] == f.matched_text

    def test_confidence_range(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan("john@example.com, 555-1234, John Smith"))
        for f in result.findings:
            assert 0.0 < f.confidence <= 1.0

    def test_duration_tracked(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan("john@example.com"))
        assert result.duration_ms > 0

    def test_score_threshold_filtering(self) -> None:
        # PERSON is opt-in, so explicit scope makes the threshold assertion nonvacuous.
        scanner = PresidioScanner(entities=["PERSON"], score_threshold=0.9)
        result = asyncio.run(scanner.scan("Maybe John from somewhere"))
        assert result.error is None
        for f in result.findings:
            assert f.confidence >= 0.9

    def test_custom_entities_filter(self) -> None:
        scanner = PresidioScanner(entities=["EMAIL_ADDRESS"])
        result = asyncio.run(scanner.scan("John at john@example.com"))
        assert result.error is None
        for f in result.findings:
            assert "email" in f.rule_id

    def test_multi_finding_message(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(
            scanner.scan("Contact John Smith at john@example.com or 555-123-4567")
        )
        assert result.error is None
        assert len(result.findings) >= 2
        rule_ids = {f.rule_id for f in result.findings}
        assert any("email" in r for r in rule_ids)
        assert any("phone" in r for r in rule_ids)

    def test_scanner_name_in_findings(self, scanner: PresidioScanner) -> None:
        result = asyncio.run(scanner.scan("john@example.com"))
        for f in result.findings:
            assert f.scanner_name == "presidio"


@requires_presidio
class TestAnonymizeIntegration:
    def _scan_and_anonymize(
        self,
        text: str,
        mode: str = "redact",
        hash_key: str | None = None,
        entities: list[str] | None = None,
    ) -> str:
        scanner = PresidioScanner(entities=entities)
        result = asyncio.run(scanner.scan(text))
        return anonymize(
            text,
            list(result.findings),
            mode=mode,  # type: ignore[arg-type]
            hash_key=hash_key,
        )

    def test_redact_removes_pii(self) -> None:
        text = "Email john@example.com please"
        result = self._scan_and_anonymize(text, mode="redact")
        assert "john@example.com" not in result
        assert "<" in result

    def test_replace_with_counters(self) -> None:
        text = "Contact John Smith or Jane Doe"
        result = self._scan_and_anonymize(text, mode="replace", entities=["PERSON"])
        assert "John Smith" not in result or "Jane Doe" not in result

    def test_hash_with_key_deterministic(self) -> None:
        text = "Email john@example.com please"
        r1 = self._scan_and_anonymize(text, mode="hash", hash_key="test-key")
        r2 = self._scan_and_anonymize(text, mode="hash", hash_key="test-key")
        assert r1 == r2
        assert "john@example.com" not in r1

    def test_mask_shows_trailing(self) -> None:
        text = "SSN is 123-45-6789"
        scanner = PresidioScanner()
        result = asyncio.run(scanner.scan(text))
        ssn_findings = [f for f in result.findings if f.position is not None]
        if ssn_findings:
            masked = anonymize(text, list(result.findings), mode="mask")
            assert "*" in masked


@pytest.mark.usefixtures("nothing_shared")
def test_availability_names_a_crash_a_missing_package_and_a_present_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib.util
    import sys
    import types

    scanner = PresidioScanner()
    scanner._load_error = RuntimeError("weakref load crash")
    scanner._load_error_retryable = False
    ok, _reason, cause = scanner.availability()
    assert ok is False
    assert cause == "load_failed"

    scanner._load_error = ImportError(
        "No module named 'presidio_analyzer'",
        name="presidio_analyzer",
    )
    ok, reason, cause = scanner.availability()
    assert ok is False
    assert cause == "absent"
    assert reason is not None

    scanner._load_error = None
    for package in ("presidio_analyzer", "presidio_anonymizer"):
        monkeypatch.delitem(sys.modules, package, raising=False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)
    ok, _reason, cause = scanner.availability()
    assert ok is False
    assert cause == "absent"

    present = types.SimpleNamespace(origin="/fake/origin")
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: present)
    ok, reason, cause = scanner.availability()
    assert (ok, reason, cause) == (True, None, None)


@pytest.mark.usefixtures("nothing_shared")
def test_a_retryable_load_is_retried_and_a_crash_is_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scanner = PresidioScanner()
    scanner._load_error = ImportError("temporary", name="presidio_analyzer")
    scanner._load_error_retryable = True
    scanner._loaded = False

    class _Flip:
        def __enter__(self) -> _Flip:
            scanner._loaded = True
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    scanner._load_lock = _Flip()  # type: ignore[assignment]
    scanner._ensure_loaded()
    assert scanner._loaded is True

    scanner._loaded = False
    scanner._load_error = RuntimeError("crash")
    scanner._load_error_retryable = True

    class _Freeze:
        def __enter__(self) -> _Freeze:
            scanner._load_error_retryable = False
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    scanner._load_lock = _Freeze()  # type: ignore[assignment]
    with pytest.raises(RuntimeError, match="crash"):
        scanner._ensure_loaded()

    scanner._load_lock = threading.Lock()
    scanner._loaded = False
    scanner._load_error = RuntimeError("still down")
    scanner._load_error_retryable = True
    monkeypatch.setattr(scanner, "availability", lambda: (False, "absent", "absent"))
    with pytest.raises(RuntimeError, match="still down"):
        scanner._ensure_loaded()

    monkeypatch.setattr(scanner, "availability", lambda: (True, None, None))
    monkeypatch.setattr(scanner, "_do_load", lambda: setattr(scanner, "_loaded", True))
    scanner._ensure_loaded()
    assert scanner._load_error is None
    assert scanner._loaded is True


@requires_presidio
async def test_prepared_directory_runs_without_network_or_child_processes() -> None:
    """The explicit prepare path works with network and pip unavailable."""
    import subprocess
    import sys
    import textwrap

    from petasos.scanners.presidio_model import prepared_model

    if prepared_model() is None:
        # A model installed as a package is a supported setup, but not this one.
        if os.environ.get("PETASOS_REQUIRE_PRESIDIO"):
            pytest.fail("run petasos scanner prepare presidio")
        pytest.skip("no prepared model; run petasos scanner prepare presidio")
    code = textwrap.dedent(
        """\
        import asyncio, sys
        import presidio_analyzer, presidio_anonymizer
        from petasos.scanners.presidio import PresidioScanner
        from petasos.scanners.presidio_model import prepared_model
        def offline(event, args):
            if event in {"socket.connect", "socket.getaddrinfo"}:
                raise OSError("network disabled for the scan proof")
            if event in {"subprocess.Popen", "os.system"}:
                raise AssertionError("scan attempted a child process")
        # Windows opens a local socket pair for an event loop; the scan is what
        # must stay off the network, so the loop exists before the block.
        loop = asyncio.new_event_loop()
        sys.addaudithook(offline)
        scanner = PresidioScanner(allow_model_download=False)
        result = loop.run_until_complete(
            scanner.scan("Email alice@example.com or call 212-555-1234.")
        )
        assert result.error is None, result.error
        assert result.findings
        assert scanner._analyzer.nlp_engine.models[0]["model_name"] == str(prepared_model())
        print("prepared model: scan succeeded without network or child processes")
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr


@requires_presidio_libs
async def test_prepared_path_removed_before_load_never_invokes_downloader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import spacy.cli

    from petasos.scanners.presidio_model import MODEL_MISSING

    missing = tmp_path / "removed-model"
    monkeypatch.setattr("petasos.scanners.presidio_model.prepared_model", lambda: missing)

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a prepared path must never trigger a download")

    monkeypatch.setattr(spacy.cli, "download", refuse)
    scanner = PresidioScanner(allow_model_download=False)
    assert (await scanner.scan("ordinary text")).error == MODEL_MISSING


@requires_presidio_libs
async def test_a_download_that_ends_in_an_exit_is_a_scan_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """spaCy's downloader calls sys.exit when its installer fails."""
    import spacy.cli
    import spacy.util

    if spacy.util.is_package("en_core_web_lg"):
        pytest.skip("the model is installed as a package, so nothing is downloaded")
    monkeypatch.setattr("petasos.scanners.presidio_model.prepared_model", lambda: None)

    def installer_failed(*args: object, **kwargs: object) -> None:
        raise SystemExit(2)

    monkeypatch.setattr(spacy.cli, "download", installer_failed)
    result = await PresidioScanner().scan("Email alice@example.com")
    assert result.findings == ()
    assert result.error is not None
    assert "petasos scanner prepare presidio" in result.error


_POSIX_USER = os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0


def _copied_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the prepared model under this test's own model directory."""
    import shutil

    from petasos.scanners import presidio_model

    source = presidio_model.prepared_model()
    if source is None:
        # A model installed as a package is a supported setup, but not this one.
        if os.environ.get("PETASOS_REQUIRE_PRESIDIO"):
            pytest.fail("run petasos scanner prepare presidio")
        pytest.skip("no prepared model; run petasos scanner prepare presidio")
    root = tmp_path / "models"
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(root))
    target = root / source.relative_to(source.parent.parent)
    shutil.copytree(source, target, symlinks=True)
    assert presidio_model.prepared_model() == target
    return target


def _scan(scanner: PresidioScanner, text: str = "Write to jane.doe@example.com today.") -> Any:
    return asyncio.run(scanner.scan(text))


@requires_presidio
def test_an_altered_model_is_refused_at_load_and_repaired_without_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.config.layers import resolve
    from petasos.hermes.scanner_setup import host_registry
    from petasos.scanners.model_check import fault_of
    from petasos.scanners.prepare import PrepareContext
    from petasos.scanners.presidio_model import MODEL_ALTERED, prepare_presidio
    from petasos.scanners.registry import REGISTRY, BuildContext, compose, is_registered

    model = _copied_model(tmp_path, monkeypatch)
    first = PresidioScanner(allow_model_download=False)
    result = _scan(first)
    assert result.error is None
    assert result.findings

    # Altered outside the guard, before the next load. A loaded scanner does
    # not load again, so the next load is a new instance's.
    with (model / "meta.json").open("ab") as stream:
        stream.write(b" ")

    def reported(*, check_models: bool) -> tuple[str, str | None]:
        found = compose(
            resolve({}).config,
            BuildContext(check_models=check_models),
            registry=host_registry(REGISTRY),
        )
        row = next(s for s in found.statuses if s.id == "presidio")
        return row.state, row.reason

    assert reported(check_models=False) == ("active", None)
    assert reported(check_models=True) == ("unavailable", MODEL_ALTERED)
    scanner = PresidioScanner(allow_model_download=False)
    refused = _scan(scanner)
    assert refused.error == MODEL_ALTERED
    fault = fault_of(refused)
    assert fault is not None and (fault.scanner_id, fault.cause) == ("presidio", "altered")
    assert scanner.availability() == (False, MODEL_ALTERED, None)
    composition = compose(resolve({}).config, BuildContext(), registry=host_registry(REGISTRY))
    status = next(s for s in composition.statuses if s.id == "presidio")
    assert is_registered(status.state)

    repaired = prepare_presidio(PrepareContext(retry_command="petasos scanner prepare presidio"))
    assert repaired.ready, repaired.sentence
    assert reported(check_models=True) == ("active", None)
    # The report clears with the repair, before any scan has loaded the model.
    assert scanner.availability() == (True, None, None)
    after = _scan(scanner)
    assert after.error is None
    assert after.findings
    assert scanner.availability() == (True, None, None)


def _seen(scanner: PresidioScanner, text: str) -> list[tuple[str, Position | None, float]]:
    result = _scan(scanner, text)
    assert result.error is None, result.error
    return [(f.rule_id, f.position, f.confidence) for f in result.findings]


@requires_presidio
def test_scanners_share_one_engine_and_keep_their_own_settings() -> None:
    text = "Dr. Alice Johnson wrote to jane.doe@example.com from 10.0.0.12 today."
    default = PresidioScanner()
    people = PresidioScanner(entities=["PERSON"])
    strict = PresidioScanner(entities=["EMAIL_ADDRESS", "IP_ADDRESS"], score_threshold=0.99)

    assert {rule for rule, _, _ in _seen(default, text)} == {
        "petasos.presidio.email_address",
        "petasos.presidio.ip_address",
    }
    assert {rule for rule, _, _ in _seen(people, text)} == {"petasos.presidio.person"}
    assert {rule for rule, _, _ in _seen(strict, text)} == {"petasos.presidio.email_address"}
    assert default._analyzer is people._analyzer is strict._analyzer


@requires_presidio
def test_scanners_sharing_an_engine_agree_with_one_scan_at_a_time() -> None:
    """Different scopes at once, from several threads, over the one engine."""
    texts = [
        f"Customer name: Dr. Alice Johnson{i}, mail user{i}@example.com, host 10.0.{i}.7, "
        f"card 4111-1111-1111-1111, call 212-555-{1000 + i}."
        for i in range(12)
    ]
    scanners = [
        PresidioScanner(),
        PresidioScanner(entities=["PERSON", "EMAIL_ADDRESS"]),
        PresidioScanner(entities=["IP_ADDRESS"], score_threshold=0.5),
    ]
    jobs = [(scanner, text) for text in texts for scanner in scanners]
    alone = [_seen(scanner, text) for scanner, text in jobs]
    assert all(alone)

    async def together() -> list[Any]:
        return await asyncio.gather(*(scanner.scan(text) for scanner, text in jobs))

    for _ in range(3):
        results = asyncio.run(together())
        assert [r.error for r in results] == [None] * len(jobs)
        assert [
            [(f.rule_id, f.position, f.confidence) for f in r.findings] for r in results
        ] == alone


@requires_presidio
def test_a_load_that_outlives_its_caller_serves_the_next_scanner() -> None:
    """Try it builds a scanner per request, with less time than a cold load takes."""
    presidio._reset_for_tests()

    async def give_up() -> None:
        await asyncio.wait_for(PresidioScanner().scan("mail a@example.com"), timeout=0.01)

    # asyncio.run joins the worker thread, so the abandoned load has finished.
    with pytest.raises(TimeoutError):
        asyncio.run(give_up())
    held = presidio._SHARED
    assert held is not None
    following = PresidioScanner()
    assert _seen(following, "mail jane.doe@example.com")
    assert following._analyzer is held.engine


@requires_presidio
def test_a_failed_scanner_recovers_once_another_has_loaded_the_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import spacy

    presidio._reset_for_tests()
    text = "mail jane.doe@example.com"
    first = PresidioScanner(allow_model_download=False)

    def unreadable(*_args: object, **_kwargs: object) -> Any:
        raise OSError("read failed")

    with monkeypatch.context() as patched:
        patched.setattr(spacy, "load", unreadable)
        assert _scan(first, text).error is not None
    # On its own a failed load is final, so a broken install is not retried per scan.
    assert _scan(first, text).error is not None
    assert first.availability()[0] is False

    assert _seen(PresidioScanner(allow_model_download=False), text)
    assert first.availability() == (True, None, None)
    assert _seen(first, text)


@requires_presidio
def test_a_loaded_engine_does_not_hide_an_altered_or_removed_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.scanners.presidio_model import MODEL_ALTERED, MODEL_MISSING

    model = _copied_model(tmp_path, monkeypatch)
    running = PresidioScanner(allow_model_download=False)
    text = "Write to jane.doe@example.com today."
    before = _seen(running, text)

    config = (model / "config.cfg").read_bytes()
    (model / "config.cfg").write_bytes(config + b"\n")
    assert _scan(PresidioScanner(allow_model_download=False)).error == MODEL_ALTERED
    # Every scanner built while the folder is as it is reports it, unscanned.
    assert PresidioScanner(allow_model_download=False).availability() == (
        False,
        MODEL_ALTERED,
        None,
    )
    # The scanner that loaded the verified files keeps working.
    assert _seen(running, text) == before

    (model / "config.cfg").write_bytes(config)
    restored = PresidioScanner(allow_model_download=False)
    assert _seen(restored, text) == before
    # The same bytes as the engine in memory: nothing is loaded a second time.
    assert restored._analyzer is running._analyzer

    model.rename(model.with_name("moved"))
    assert _scan(PresidioScanner(allow_model_download=False)).error == MODEL_MISSING


@requires_presidio
@pytest.mark.skipif(not _POSIX_USER, reason="POSIX permissions as an ordinary user")
@pytest.mark.parametrize("warm", [False, True])
def test_an_unreadable_model_file_is_refused_until_access_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, warm: bool
) -> None:
    model = _copied_model(tmp_path, monkeypatch)
    target = model / "meta.json"
    before = target.stat()
    if warm:
        # An engine already in memory must not vouch for files nobody can read.
        assert _scan(PresidioScanner(allow_model_download=False)).error is None
    scanner = PresidioScanner(allow_model_download=False)
    target.chmod(0)
    try:
        refused = _scan(scanner)
        assert refused.error is not None
        assert not refused.findings
    finally:
        target.chmod(0o644)
    after = target.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    # No setup ran: a read error is not remembered.
    result = _scan(scanner)
    assert result.error is None
    assert result.findings
