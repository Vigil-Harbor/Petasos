"""Merge findings and preserve policy floors and coverage claims."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from petasos.config.floors import INJECTION_FAMILY, INJECTION_PREFIX
from petasos.model import (
    ScanCoverage,
    ScanFinding,
    ScanResult,
    Severity,
    SuppressedMatch,
    at_least,
    severity_rank,
)
from petasos.scanners.minimal.taxonomy import _STRUCTURAL_RULE_IDS

_logger = logging.getLogger("petasos.pipeline")

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from petasos.config.sections import RulesConfig
    from petasos.model import Direction, FloorScope

# Lower rank claims less coverage. Two scanners may share a name (Pipeline does not
# require unique names), so a collision keeps the claim that examined the least
# rather than whichever scanner finished last. Every result stays in scanner_results.
_COVERAGE_CLAIM_RANK: dict[str, int] = {
    "error": 0,
    "partial": 1,
    "unsupported": 2,
    "no_targets": 3,
    "complete": 4,
}


def _coverage_claim(coverage: ScanCoverage) -> tuple[int, int, int]:
    return (
        _COVERAGE_CLAIM_RANK[coverage.status],
        coverage.examined_chars,
        coverage.completed_target_count,
    )


def _merge_backend_coverage(
    scanner_results: Sequence[ScanResult],
) -> dict[str, ScanCoverage] | None:
    merged: dict[str, ScanCoverage] = {}
    for r in scanner_results:
        if r.coverage is None:
            continue
        current = merged.get(r.scanner_name)
        if current is None:
            merged[r.scanner_name] = r.coverage
        elif r.coverage != current:
            _logger.debug("duplicate scanner name %s reports differing coverage", r.scanner_name)
            if _coverage_claim(r.coverage) < _coverage_claim(current):
                merged[r.scanner_name] = r.coverage
    return merged or None


_STRUCTURAL_RULE_PREFIX = "petasos.syntactic.structural."
_SELFMOD_RULE_PREFIX = "petasos.selfmod."


def _is_floor_rule(
    rule_id: str,
    direction: Direction = "inbound",
    scope: FloorScope = "all",
) -> bool:
    # See docs/architecture/rationale.md, "Finding suppression floors".
    if rule_id in _STRUCTURAL_RULE_IDS or rule_id.startswith(_STRUCTURAL_RULE_PREFIX):
        return True
    if rule_id.startswith(_SELFMOD_RULE_PREFIX):
        return True
    if rule_id.startswith(INJECTION_PREFIX):
        # See docs/architecture/rationale.md, "Finding suppression floors".
        return not (scope == "inbound" and direction == "outbound")
    return False


def is_credential(finding: ScanFinding) -> bool:
    """True for something that looks like a key, token or password, at any severity."""
    return finding.finding_type == "credential"


def is_notice(finding: ScanFinding) -> bool:
    """True for a credential, or a hidden-instruction finding of low or info severity.

    It is recorded, told to the agent when it reads one, and adds no risk. See
    docs/architecture/rationale.md, "Findings that are only a notice".
    """
    return (
        is_credential(finding)
        or finding.rule_id.startswith(INJECTION_PREFIX)
        and finding.severity
        in (
            Severity.LOW,
            Severity.INFO,
        )
    )


def risk_rule_ids(findings: Sequence[ScanFinding]) -> list[str]:
    """The rules of ``findings`` that count toward the conversation's risk.

    A notice adds none by itself. Beside a serious finding every match counts,
    because a capped step is all or nothing and the serious one may be too light alone.
    A credential never counts, however serious its rule says it is.
    """
    risky = [f for f in findings if not is_credential(f)]
    serious = any(at_least(f.severity, Severity.HIGH) for f in risky)
    return [f.rule_id for f in risky if serious or not is_notice(f)]


def is_turned_off(
    rule_id: str, suppress: Collection[str], direction: Direction, scope: FloorScope
) -> bool:
    listed = rule_id in suppress or (
        INJECTION_FAMILY in suppress and rule_id.startswith(INJECTION_PREFIX)
    )
    return listed and not _is_floor_rule(rule_id, direction, scope)


def _suppress_scanner_findings(
    results: list[ScanResult],
    suppress_rules: frozenset[str],
    direction: Direction = "inbound",
    scope: FloorScope = "all",
) -> list[ScanResult]:
    """Drop findings whose rule_id is suppressed and NOT on the floor, per scanner.

    ``replace(r, findings=kept)`` mutates ONLY ``findings``; ``scanner_name``,
    ``error``, and ``duration_ms`` are preserved, so ``_compute_safe``'s ML-failure
    accounting and the degraded fail-mode block are unaffected (suppression never
    empties an errored result's error). A drop is logged at DEBUG so a later "why
    was nothing flagged?" is a log grep, not a guess — the only runtime trace that
    a profile suppressed a finding.
    """
    out: list[ScanResult] = []
    for r in results:
        kept = tuple(
            f for f in r.findings if not is_turned_off(f.rule_id, suppress_rules, direction, scope)
        )
        if len(kept) != len(r.findings):
            dropped = sorted({f.rule_id for f in r.findings} - {f.rule_id for f in kept})
            _logger.debug("profile suppressed %s on scanner %s", dropped, r.scanner_name)
            out.append(replace(r, findings=kept))
        else:
            out.append(r)
    return out


def apply_rules(
    rules: RulesConfig, findings: tuple[ScanFinding, ...], direction: Direction
) -> tuple[ScanFinding, ...]:
    """``findings`` after the suppression, confidence and severity settings in ``rules``."""
    findings = _suppress_scanner_findings(
        [ScanResult(scanner_name="policy", findings=findings)],
        frozenset(rules.suppress),
        direction,
        rules.injection_floor_scope,
    )[0].findings
    if rules.confidence_floor > 0.0:
        findings = tuple(f for f in findings if f.confidence >= rules.confidence_floor)

    if rules.severity_overrides:
        overridden: list[ScanFinding] = []
        for f in findings:
            override = rules.severity_overrides.get(f.rule_id)
            if override is None:
                # Structural findings bypass retargeting; the floor branch handles injection.
                overridden.append(f)
                continue
            if _is_floor_rule(f.rule_id, direction, rules.injection_floor_scope):
                # Injection floor overrides can only promote severity.
                try:
                    override_sev = Severity(override)
                except ValueError:
                    overridden.append(f)
                    continue
                if severity_rank(override_sev) > severity_rank(f.severity):
                    overridden.append(replace(f, severity=override_sev))
                else:
                    overridden.append(f)
            else:
                try:
                    override_sev = Severity(override)
                except ValueError:
                    overridden.append(f)
                    continue
                overridden.append(replace(f, severity=override_sev))
        findings = tuple(overridden)

    return findings


def suppressed_matches(
    results: Sequence[ScanResult], rules: RulesConfig, direction: Direction
) -> tuple[SuppressedMatch, ...]:
    """Each rule that matched and that ``rules`` drops, once per setting."""
    found: dict[SuppressedMatch, None] = {}
    for finding in (f for r in results for f in r.findings):
        rule_id = finding.rule_id
        if is_turned_off(rule_id, rules.suppress, direction, rules.injection_floor_scope):
            found[SuppressedMatch(rule_id, "rules.suppress")] = None
        elif rules.confidence_floor > 0.0 and finding.confidence < rules.confidence_floor:
            found[SuppressedMatch(rule_id, "rules.confidence_floor")] = None
    return tuple(found)


_STANDALONE_TIER3_CRITICAL_COUNT = 3


def _standalone_tier3_check(findings: tuple[ScanFinding, ...]) -> bool:
    critical_count = sum(
        1 for f in findings if f.severity == Severity.CRITICAL and not is_credential(f)
    )
    return critical_count >= _STANDALONE_TIER3_CRITICAL_COUNT


def _one_per_place(credentials: list[ScanFinding]) -> list[ScanFinding]:
    """The strongest of the credential findings that overlap, in text order."""
    kept: list[ScanFinding] = []
    end = -1
    for f in sorted(credentials, key=lambda f: f.position.start if f.position else -1):
        if f.position is None or not kept or f.position.start >= end:
            kept.append(f)
        elif (severity_rank(f.severity), f.confidence) > (
            severity_rank(kept[-1].severity),
            kept[-1].confidence,
        ):
            kept[-1] = f
        end = max(end, f.position.end if f.position else -1)
    return list(dict.fromkeys(kept))


def _start(finding: ScanFinding) -> int:
    return finding.position.start if finding.position else -1


def _priority(finding: ScanFinding) -> tuple[int, float]:
    return severity_rank(finding.severity), finding.confidence


def _is_protected_from(
    finding: ScanFinding, other: ScanFinding, direction: Direction, scope: FloorScope
) -> bool:
    return _is_floor_rule(finding.rule_id, direction, scope) and not _is_floor_rule(
        other.rule_id, direction, scope
    )


def _replaces(
    finding: ScanFinding, notice: ScanFinding, direction: Direction, scope: FloorScope
) -> bool:
    """Whether a finding over the same text says more than ``notice`` and may stand for it."""
    assert finding.position is not None
    assert notice.position is not None
    return (
        finding.position.start < notice.position.end
        and notice.position.start < finding.position.end
        and _priority(finding) > _priority(notice)
        and not _is_protected_from(notice, finding, direction, scope)
    )


def _resolve_overlaps(
    findings: list[ScanFinding], direction: Direction, scope: FloorScope
) -> list[ScanFinding]:
    """The strongest of the findings that overlap, and every protected one it would erase."""
    if not findings:
        return []
    surviving: list[ScanFinding] = []
    current, *rest = sorted(findings, key=_start)
    for nxt in rest:
        assert current.position is not None
        assert nxt.position is not None
        if nxt.position.start >= current.position.end or _priority(nxt) == _priority(current):
            surviving.append(current)
            current = nxt
        elif _priority(nxt) > _priority(current):
            if _is_protected_from(current, nxt, direction, scope):
                surviving.append(current)
            current = nxt
        elif _is_protected_from(nxt, current, direction, scope):
            surviving.append(nxt)
    surviving.append(current)
    return surviving


def merge_findings(
    results: Sequence[ScanResult],
    *,
    direction: Direction = "inbound",
    scope: FloorScope = "all",
) -> tuple[ScanFinding, ...]:
    """Resolve overlaps by severity/confidence without evicting protected signals."""
    all_findings: list[ScanFinding] = []
    for r in results:
        all_findings.extend(r.findings)

    if not all_findings:
        return ()

    # Kept beside whatever else they overlap. A command that carries a key is both.
    credentials = _one_per_place([f for f in all_findings if is_credential(f)])
    originals: dict[tuple[str, int | None, int | None], ScanFinding] = {}
    positioned: list[ScanFinding] = []
    unpositioned: list[ScanFinding] = []
    for f in all_findings:
        if is_credential(f):
            continue
        if f.scanner_name == "semgrep" and f.position_basis == "original":
            originals.setdefault(
                (
                    f.rule_id,
                    f.position.start if f.position else None,
                    f.position.end if f.position else None,
                ),
                f,
            )
        elif f.position is not None:
            positioned.append(f)
        else:
            unpositioned.append(f)

    # A notice adds no risk, so it never decides which of the others is kept.
    kept = _resolve_overlaps([f for f in positioned if not is_notice(f)], direction, scope)
    notices = _resolve_overlaps([f for f in positioned if is_notice(f)], direction, scope)
    kept += [n for n in notices if not any(_replaces(f, n, direction, scope) for f in kept)]
    kept.sort(key=_start)
    return (*kept, *unpositioned, *originals.values(), *credentials)


def _compute_safe(
    findings: tuple[ScanFinding, ...],
    scanner_results: Sequence[ScanResult],
    fail_mode: str,
) -> bool:
    if fail_mode not in ("open", "closed", "degraded"):
        _logger.warning("fail_mode %r is invalid, falling back to 'degraded'", fail_mode)
        fail_mode = "degraded"
    safe = True
    for f in findings:
        if at_least(f.severity, Severity.HIGH):
            safe = False
            break

    syntactic_error = False
    ml_total = 0
    ml_errored = 0
    for r in scanner_results:
        if r.scanner_name == "minimal":
            if r.error is not None:
                syntactic_error = True
            continue
        ml_total += 1
        if r.error is not None:
            ml_errored += 1

    if syntactic_error and fail_mode in ("degraded", "closed"):
        safe = False

    if ml_total == 0:
        return safe

    partial_failure = 0 < ml_errored < ml_total
    all_ml_failure = ml_errored == ml_total

    if fail_mode == "degraded":
        if partial_failure or all_ml_failure:
            safe = False
    elif fail_mode == "open":
        pass
    elif fail_mode == "closed" and (partial_failure or all_ml_failure):
        safe = False

    return safe
