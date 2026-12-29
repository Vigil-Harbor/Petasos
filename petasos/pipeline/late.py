"""Count and record what an ingestion scan finds past the inspected head."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import TYPE_CHECKING

from petasos.model import Severity, at_least
from petasos.pipeline.findings import risk_rule_ids

if TYPE_CHECKING:
    from petasos.model import Direction, PipelineResult, ScanFinding
    from petasos.pipeline.pipeline import Pipeline
    from petasos.session.frequency import FrequencyUpdateResult


async def _count_late_findings(
    pipeline: Pipeline,
    head: PipelineResult,
    findings: tuple[ScanFinding, ...],
    text: str,
    session_id: str | None,
    *,
    weight_cap: float | None,
    direction: Direction,
) -> PipelineResult:
    """Record the serious findings past the inspected head, and count them once.

    ``findings`` are those of all of ``text``. They get an audit record of
    their own, and alerts under the usual limits. They add at most one step,
    none when the head made its step, and none when this conversation had the
    same text lately.
    Nothing here waits, so a finished scan is never lost to its time limit.
    """
    late = tuple(
        f for f in findings if at_least(f.severity, Severity.HIGH) and f not in head.findings
    )
    if not late:
        return head
    errors = list(head.errors)
    update = None
    try:
        update = await _count_late_step(
            pipeline, head, findings, late, text, session_id, weight_cap=weight_cap
        )
    except Exception as exc:
        errors.append(f"frequency hook: {exc}")
    told = replace(head, safe=False, findings=late)
    if update is not None:
        tier = await pipeline._escalation_hook(update, session_id)
        told = replace(
            told,
            session_score=update.current_score,
            escalation_tier=tier if head.escalation_tier != "tier3" else "tier3",
        )
    audit_error = await pipeline._audit_hook(told, session_id, update, direction)
    if audit_error is not None:
        errors.append(audit_error)
    errors.extend(await pipeline._alert_hook(told, session_id, update, rest_of=head))
    return replace(told, safe=head.safe, findings=head.findings, errors=tuple(errors))


async def _count_late_step(
    pipeline: Pipeline,
    head: PipelineResult,
    findings: tuple[ScanFinding, ...],
    late: tuple[ScanFinding, ...],
    text: str,
    session_id: str | None,
    *,
    weight_cap: float | None,
) -> FrequencyUpdateResult | None:
    """Add the step of the late findings, or return ``None`` when they add none."""
    late = tuple(f for f in late if risk_rule_ids((f,)))
    if not late or session_id is None or not pipeline._is_enabled("frequency"):
        return None
    weigh = pipeline._frequency_tracker.weight_of
    if weight_cap is None:
        # Without a cap there is no step: the heaviest finding of a text counts.
        serious = tuple(f for f in head.findings if at_least(f.severity, Severity.HIGH))
        if weigh(risk_rule_ids(serious)) > 0:
            return None
        findings = (max(late, key=lambda f: weigh((f.rule_id,))),)
    elif not weigh(risk_rule_ids(head.findings)) < weight_cap <= weigh(risk_rule_ids(findings)):
        return None
    text_id = hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()
    if not pipeline._frequency_tracker.is_new_text(session_id, text_id):
        return None
    update = await pipeline._frequency_hook(findings, session_id, weight_cap=weight_cap)
    return None if update is None or update.rate_limited else update
