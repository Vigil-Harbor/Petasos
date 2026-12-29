"""Expose bounded session risk, audit, alert and lineage helpers."""

from typing import TYPE_CHECKING

from petasos.model import Alert, AuditEvent
from petasos.moved import old_name
from petasos.session.alerting import AlertManager
from petasos.session.audit import AuditEmitter
from petasos.session.escalation import (
    TIER3_FLOOR,
    EscalationResult,
    derive_tier,
    evaluate_escalation,
    evaluate_tier,
    max_tier,
)
from petasos.session.frequency import FrequencyTracker, FrequencyUpdateResult, SessionToken
from petasos.session.lineage import LineageRegistry

__all__ = [
    "Alert",
    "AlertManager",
    "AuditEmitter",
    "AuditEvent",
    "EscalationResult",
    "FrequencyTracker",
    "derive_tier",
    "FrequencyUpdateResult",
    "LineageRegistry",
    "max_tier",
    "SessionToken",
    "TIER3_FLOOR",
    "evaluate_escalation",
    "evaluate_tier",
]


if not TYPE_CHECKING:
    # Hidden from type checkers, which should report the old import.
    def __getattr__(name: str) -> object:
        return old_name(__name__, name)
