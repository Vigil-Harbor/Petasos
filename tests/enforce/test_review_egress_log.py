"""Third-party PII finding prose does not enter the operator log."""

from __future__ import annotations

from petasos.enforce import Block
from petasos.model import Severity
from tests.enforce.test_decisions import _decide, _finding, _guard


def test_pii_egress_log_uses_the_rule_and_severity() -> None:
    finding = _finding(
        "custom.pii.value",
        finding_type="pii",
        message="sensitive matched value from a third party",
        severity=Severity.HIGH,
    )
    decision, logs, _events = _decide(_guard(finding), tool="send_email", egress=True)
    assert isinstance(decision, Block)
    assert all(finding.message not in line for line in logs)
    assert any(finding.rule_id in line and "HIGH" in line for line in logs)
