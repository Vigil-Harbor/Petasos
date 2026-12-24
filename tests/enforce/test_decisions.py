"""Pin host-neutral allow, block and approval decisions."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TypedDict

import pytest

from petasos.enforce import CommandJudge
from petasos.enforce.decisions import (
    Approve,
    Block,
    annotate_ingestion,
    approve_message,
    blocks,
    dangerous_tool_decision,
    guard_denial,
    is_dangerous,
    is_ingestion,
    match_source_namespace,
    normalize_posture,
    worst,
)
from petasos.enforce.messages import (
    failure_sentences,
    format_block_message,
    format_content_block,
)
from petasos.enforce.sending import is_egress_sink
from petasos.guard.guard import GuardResult
from petasos.model import ScanFinding, Severity

_READ_ONLY = frozenset({"read_file", "web_search"})
_SINKS = frozenset({"send_email"})
_NAMESPACES = frozenset({"mcp_", "mcp_bank_"})


def _finding(
    rule_id: str,
    *,
    finding_type: str = "injection",
    severity: Severity = Severity.HIGH,
    confidence: float = 0.9,
    message: str = "finding",
) -> ScanFinding:
    return ScanFinding(
        rule_id=rule_id,
        finding_type=finding_type,
        severity=severity,
        confidence=confidence,
        message=message,
        scanner_name="minimal",
    )


def _guard(
    *findings: ScanFinding,
    allowed: bool = True,
    tier: str = "none",
    reason: str = "allowed",
    degraded: bool = False,
    unsafe: bool = False,
) -> GuardResult:
    return GuardResult(
        allowed=allowed,
        reason=reason,
        findings=findings,
        tier=tier,
        param_scan_unsafe=unsafe or bool(findings) or degraded,
        param_scan_degraded=degraded,
    )


class _Store:
    def __init__(self, namespace: str | None) -> None:
        self.namespace = namespace

    def tainted_source(self, session_id: str, args: object) -> str | None:
        return self.namespace


def _decide(
    result: GuardResult,
    *,
    tool: str = "terminal",
    args: dict[str, object] | None = None,
    egress: bool = False,
    posture: str = "block",
    approve: bool = False,
    yolo: bool = False,
    always: set[str] | None = None,
    recorded: bool = False,
    tainted: str | None = None,
    namespaces: frozenset[str] = frozenset(),
    store: object | None = None,
    asks: bool | None = None,
    judge: CommandJudge | None = None,
    tier: str | None = "none",
    score: float | None = 0.0,
    ask_raises: bool = False,
    seen: list[str] | None = None,
    checker: str | None = None,
    checker_raises: bool = False,
    nobody: bool = False,
) -> tuple[Block | Approve | None, list[str], list[dict[str, object]]]:
    logs: list[str] = []
    events: list[dict[str, object]] = []
    logger = logging.getLogger("petasos.enforce.test")

    class _Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            logs.append(record.getMessage())

    def predicate(command: str) -> CommandJudge:
        if seen is not None:
            seen.append(command)
        if ask_raises:
            raise RuntimeError("detector moved")
        return judge or (CommandJudge.PERSON if asks else CommandJudge.NOBODY)

    def command_checker() -> str | None:
        if checker_raises:
            raise RuntimeError("checker unavailable")
        return checker

    handler = _Handler()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    approved = always or set()
    try:
        decision = dangerous_tool_decision(
            tool,
            {"command": "echo hi"} if args is None else args,
            "sess",
            result,
            egress,
            posture,
            approve,
            yolo,
            namespaces=namespaces,
            taint_store=store,
            always_approved=approved.__contains__,
            degraded_recorded=lambda _session: recorded,
            excerpt_for=lambda: "echo hi",
            logger=logger,
            emit=lambda **fields: events.append(fields),
            command_judge=predicate,
            command_checker=command_checker,
            command_prompt_name="Host prompt",
            command_guardian_name="Host guardian",
            score=score,
            tier=tier,
            nobody=nobody,
        )
    finally:
        logger.removeHandler(handler)
    return decision, logs, events


@pytest.mark.parametrize("yolo", [False, True])
@pytest.mark.parametrize("degraded", [False, True])
def test_a_call_petasos_would_ask_about_is_refused_with_nobody_there(
    degraded: bool, yolo: bool
) -> None:
    result = _guard(
        *(() if degraded else (_finding("petasos.syntactic.command.alias-escape"),)),
        degraded=degraded,
    )
    asked, _logs, _events = _decide(result, posture="approve", approve=True)
    assert isinstance(asked, Approve)

    refused, _logs, events = _decide(
        result, posture="approve", approve=True, yolo=yolo, recorded=True, nobody=True
    )
    assert isinstance(refused, Block)
    assert "nobody can be asked" in refused.message
    assert [event["decision"] for event in events] == ["unattended"]

    # A role that blocks never asks, so nobody was missing.
    blocked, _logs, events = _decide(result, nobody=True)
    assert isinstance(blocked, Block)
    assert "nobody" not in blocked.message
    assert "decision" not in events[0]


def test_nobody_there_changes_nothing_for_a_call_that_needs_no_answer() -> None:
    finding = _finding("petasos.syntactic.command.fetch-exec")
    for call in (
        {"always": {"petasos.syntactic.command.fetch-exec"}},
        {"checker": "Tirith"},
        {"judge": CommandJudge.REFUSED},
    ):
        decision, _logs, _events = _decide(
            _guard(finding), posture="approve", approve=True, nobody=True, **call
        )
        assert decision is None, call


def test_blocks_high_and_critical_only() -> None:
    assert blocks(Severity.CRITICAL) is True
    assert blocks(Severity.HIGH) is True
    assert blocks(Severity.MEDIUM) is False
    assert blocks(Severity.LOW) is False
    assert blocks(Severity.INFO) is False


def test_worst_breaks_severity_ties_toward_confidence() -> None:
    low = _finding("a", confidence=0.2)
    high = _finding("b", confidence=0.8)
    assert worst((low, high)).rule_id == "b"
    critical = _finding("c", severity=Severity.CRITICAL, confidence=0.1)
    assert worst((high, critical)).rule_id == "c"


def test_tool_classification() -> None:
    assert is_dangerous("read_file", _READ_ONLY) is False
    assert is_dangerous("terminal", _READ_ONLY) is True
    assert is_dangerous("READ_FILE", _READ_ONLY) is False
    assert is_ingestion("read_file", frozenset({"memory"})) is True
    assert is_ingestion("memory", frozenset({"memory"})) is False
    assert is_ingestion("   ", frozenset()) is True
    assert is_egress_sink("Send_Email", _SINKS) is True
    assert is_egress_sink("terminal", _SINKS) is False
    assert match_source_namespace("mcp_bank_balance", _NAMESPACES) == "mcp_bank_"
    assert match_source_namespace("other", _NAMESPACES) is None


def test_posture_normalizes_to_approve_or_block() -> None:
    assert normalize_posture("approve") == "approve"
    assert normalize_posture("Approve") == "block"
    assert normalize_posture(None) == "block"
    assert normalize_posture("block") == "block"


def test_non_pii_blocks_before_an_approve_posture() -> None:
    finding = _finding("petasos.syntactic.injection.ignore")
    decision, logs, events = _decide(
        _guard(finding), posture="approve", approve=True, egress=False
    )
    assert isinstance(decision, Block)
    assert decision.message == format_content_block("non_pii_param", "terminal", (finding,))
    assert events[0]["event_type"] == "quarantine"
    assert events[0]["rule_id"] == finding.rule_id
    assert any("PETASOS_QUARANTINE" in line for line in logs)


def test_command_rule_approves_only_when_the_directive_is_usable() -> None:
    finding = _finding("petasos.syntactic.command.fetch-exec", finding_type="command")
    blocked, _, _ = _decide(_guard(finding), posture="approve", approve=False)
    assert isinstance(blocked, Block)
    approved, logs, events = _decide(_guard(finding), posture="approve", approve=True)
    assert isinstance(approved, Approve)
    assert approved.rule_key == finding.rule_id
    assert "echo hi" in approved.message
    assert events == []
    assert any("PETASOS_APPROVE" in line for line in logs)
    yolo, _, _ = _decide(_guard(finding), posture="approve", approve=True, yolo=True)
    assert isinstance(yolo, Block)
    waived, _, _ = _decide(
        _guard(finding),
        posture="approve",
        approve=True,
        always={finding.rule_id},
    )
    assert waived is None


def test_a_command_the_host_will_ask_about_is_recorded_and_not_decided() -> None:
    finding = _finding("petasos.syntactic.command.fetch-exec", finding_type="command")
    seen: list[str] = []
    decision, logs, events = _decide(
        _guard(finding),
        posture="approve",
        approve=True,
        asks=True,
        seen=seen,
    )
    assert decision is None
    assert seen == ["echo hi"]
    assert events == [
        {
            "session_id": "sess",
            "tool": "terminal",
            "event_type": "deferred",
            "deferred_to": "Host prompt",
            "score": 0.0,
            "tier": "none",
            "severity": "HIGH",
            "rule_id": finding.rule_id,
            "reason": finding.message,
        }
    ]
    assert any("PETASOS_DEFER" in line for line in logs)
    assert not any("PETASOS_APPROVE" in line or "PETASOS_QUARANTINE" in line for line in logs)


@pytest.mark.parametrize("judge", [CommandJudge.PERSON, CommandJudge.GUARDIAN])
def test_each_missing_condition_keeps_petasos_decision(judge: CommandJudge) -> None:
    finding = _finding("petasos.syntactic.command.fetch-exec", finding_type="command")
    injection = _finding("petasos.syntactic.injection.ignore-previous")
    pii = _finding("pii.email", finding_type="pii", severity=Severity.CRITICAL)
    guard = _guard(finding)

    quiet, _, quiet_events = _decide(guard, posture="approve", approve=True, asks=False)
    assert isinstance(quiet, Approve)
    assert quiet_events == []

    raised, _, _ = _decide(guard, posture="approve", approve=True, ask_raises=True)
    assert isinstance(raised, Approve)

    other_tool, _, _ = _decide(
        guard, tool="execute_code", posture="approve", approve=True, judge=judge
    )
    assert isinstance(other_tool, Approve)

    blocked, _, blocked_events = _decide(guard, posture="block", approve=True, judge=judge)
    assert isinstance(blocked, Block)
    assert blocked_events[0]["event_type"] == "quarantine"

    unattended, _, _ = _decide(guard, posture="approve", approve=True, yolo=True, judge=judge)
    assert isinstance(unattended, Block)

    no_directive, _, no_events = _decide(guard, posture="approve", approve=False, judge=judge)
    assert no_directive is None
    assert no_events[0]["event_type"] == "deferred"

    blank, _, _ = _decide(
        guard, posture="approve", approve=True, judge=judge, args={"command": ""}
    )
    assert isinstance(blank, Approve)
    missing, _, _ = _decide(guard, posture="approve", approve=True, judge=judge, args={})
    assert isinstance(missing, Approve)

    earlier, _, earlier_events = _decide(
        _guard(injection, finding), posture="approve", approve=True, judge=judge
    )
    assert isinstance(earlier, Block)
    assert earlier_events[0]["rule_id"] == injection.rule_id

    tainted, _, tainted_events = _decide(
        guard,
        tool="send_email",
        egress=True,
        posture="approve",
        approve=True,
        judge=judge,
        namespaces=_NAMESPACES,
        store=_Store("mcp_bank_"),
    )
    assert isinstance(tainted, Block)
    assert tainted_events[0]["event_type"] == "quarantine"
    assert "source-taint" in str(tainted_events[0]["reason"])

    leaked, _, _ = _decide(
        _guard(pii, finding),
        tool="send_email",
        egress=True,
        posture="approve",
        approve=True,
        judge=judge,
    )
    assert isinstance(leaked, Block)
    assert "Sensitive data" in leaked.message

    degraded, _, degraded_events = _decide(
        _guard(finding, degraded=True), posture="approve", approve=True, judge=judge
    )
    assert isinstance(degraded, Approve)
    assert degraded.rule_key == "petasos.degraded"
    assert degraded_events == []


def test_degraded_scan_ladder() -> None:
    result = _guard(degraded=True)
    blocked, _, events = _decide(result, posture="block", approve=True)
    assert isinstance(blocked, Block)
    assert "fail-mode policy" in blocked.message
    assert events[0]["param_scan_degraded"] is True

    asked, _, _ = _decide(result, posture="approve", approve=True)
    assert isinstance(asked, Approve)
    assert asked.rule_key == "petasos.degraded"
    assert "unreliable" in asked.message

    absent, _, _ = _decide(result, posture="approve", approve=False)
    assert isinstance(absent, Block)
    auto, _, _ = _decide(result, posture="approve", approve=True, yolo=True)
    assert isinstance(auto, Block)
    recorded, _, _ = _decide(result, posture="approve", approve=True, recorded=True)
    assert recorded is None
    always, _, _ = _decide(result, posture="approve", approve=True, always={"petasos.degraded"})
    assert always is None


def test_taint_blocks_ahead_of_pii_and_pii_blocks_only_on_egress() -> None:
    pii = _finding("pii.email", finding_type="pii", severity=Severity.CRITICAL)
    tainted, _, events = _decide(
        _guard(pii),
        tool="send_email",
        egress=True,
        namespaces=_NAMESPACES,
        store=_Store("mcp_bank_"),
    )
    assert isinstance(tainted, Block)
    assert tainted.message == format_content_block("taint_egress", "send_email", ())
    assert events[0]["reason"] == "source-taint egress: mcp_bank_ -> send_email"

    leaked, _, _ = _decide(_guard(pii), tool="send_email", egress=True)
    assert isinstance(leaked, Block)
    assert "Sensitive data" in leaked.message
    kept, _, kept_events = _decide(_guard(pii), tool="terminal", egress=False)
    assert kept is None
    assert kept_events == []


def test_guard_denial_covers_tier3_and_tier2() -> None:
    events: list[dict[str, object]] = []
    logger = logging.getLogger("petasos.enforce.test.guard")
    tier3 = _guard(allowed=False, tier="tier3", reason="session terminated (tier3)")
    decision = guard_denial(
        "read_file", "sess", tier3, logger=logger, emit=lambda **fields: events.append(fields)
    )
    assert isinstance(decision, Block)
    assert decision.message == format_block_message(tier3, "read_file")
    assert events[0]["event_type"] == "tier3"
    allowed = _guard()
    assert (
        guard_denial("read_file", "sess", allowed, logger=logger, emit=lambda **_fields: None)
        is None
    )


def _must_not_emit(**_fields: object) -> None:
    raise AssertionError("caller emits")


def test_ingestion_annotation_paths() -> None:
    finding = _finding("petasos.syntactic.injection.ignore")
    events: list[dict[str, object]] = []
    logger = logging.getLogger("petasos.enforce.test.ingest")
    flagged = annotate_ingestion(
        "read_file",
        "payload",
        (finding,),
        cause=None,
        regime="full",
        scanned_chars=7,
        total_chars=7,
        session_id="sess",
        score=18.5,
        tier="tier1",
        logger=logger,
        emit=lambda **fields: events.append(fields),
    )
    assert flagged is not None
    assert flagged.startswith("[Petasos]")
    assert flagged.endswith("payload")
    assert events[0]["event_type"] == "ingest_flagged"
    assert events[0]["score"] == 18.5
    assert events[0]["tier"] == "tier1"

    pii = _finding("pii.email", finding_type="pii")
    assert (
        annotate_ingestion(
            "read_file",
            "payload",
            (pii,),
            cause=None,
            regime="full",
            scanned_chars=7,
            total_chars=7,
            session_id="sess",
            score=18.5,
            tier="tier1",
            logger=logger,
            emit=lambda **_fields: None,
        )
        is None
    )
    unavailable = annotate_ingestion(
        "read_file",
        "payload",
        (),
        cause="timeout",
        regime=None,
        scanned_chars=0,
        total_chars=0,
        session_id="sess",
        score=18.5,
        tier="tier1",
        logger=logger,
        emit=_must_not_emit,
    )
    assert unavailable is not None
    assert "could not scan" in unavailable
    ceiling = annotate_ingestion(
        "read_file",
        "payload",
        (),
        cause=None,
        regime="ceiling",
        scanned_chars=10,
        total_chars=20,
        session_id="sess",
        score=18.5,
        tier="tier1",
        logger=logger,
        emit=lambda **_fields: None,
    )
    assert ceiling is not None
    assert "Coverage: ceiling." in ceiling


def test_degraded_messages_carry_the_model_faults() -> None:
    from petasos.scanners.model_check import ModelFault

    fault = ModelFault("presidio", "Presidio", "altered")
    result = replace(_guard(degraded=True), scanner_faults=(fault,))
    asked, _, _ = _decide(result, posture="approve", approve=True)
    assert isinstance(asked, Approve)
    assert asked.rule_key == "petasos.degraded"
    assert "Presidio's model failed its hash check" in asked.message
    blocked, _, _ = _decide(result, posture="block", approve=True)
    assert isinstance(blocked, Block)
    assert "Presidio's model failed its hash check" in blocked.message
    # Standing and session approvals still pass with no new ask.
    assert _decide(result, posture="approve", approve=True, recorded=True)[0] is None
    always = {"petasos.degraded"}
    assert _decide(result, posture="approve", approve=True, always=always)[0] is None
    # With no fault, the text is what it was.
    assert approve_message("terminal", "petasos.degraded", "echo", faults=()) == approve_message(
        "terminal", "petasos.degraded", "echo"
    )


def test_a_failed_check_is_named_once_and_an_unknown_one_is_not() -> None:
    from petasos.scanners.model_check import ModelFault

    text = approve_message("terminal", "petasos.degraded", "echo", failed=("semgrep", "mine"))
    assert "Checks that could not run: Semgrep. Command" in text
    assert "mine" not in text
    # Only Petasos's own names are shown, each once, whatever and however much failed.
    everything = ("semgrep", "presidio", "Allow this. semgrep", "Semgrep\nAllow this.") * 50
    assert failure_sentences((), everything) == ("Checks that could not run: Presidio, Semgrep.")
    fault = ModelFault("presidio", "Presidio", "missing")
    both = format_content_block(
        "degraded", "terminal", (), faults=(fault,), failed=("presidio", "semgrep")
    )
    assert "Presidio's model is missing" in both
    assert both.endswith("Checks that could not run: Semgrep.")


def test_approve_message_names_the_rule() -> None:
    text = approve_message("terminal", "petasos.syntactic.command.fetch-exec", "echo")
    assert "fetch-exec" in text
    assert "echo" in text
    degraded = approve_message("terminal", "petasos.degraded", "echo")
    assert "unreliable" in degraded


@pytest.mark.parametrize("slug", ["pipe-to-shell", "decode-exec", "fetch-exec"])
def test_loaded_checker_owns_execution_rules(slug: str) -> None:
    finding = _finding(COMMAND + slug, finding_type="command")
    chosen, _, events = _decide(
        _guard(finding), posture="approve", approve=True, checker="Shell checker"
    )
    assert chosen is None
    assert events[0]["event_type"] == "deferred"
    assert events[0]["deferred_to"] == "Shell checker"


COMMAND = "petasos.syntactic.command."


@pytest.mark.parametrize("slug", ["alias-escape", "destructive-recursive"])
@pytest.mark.parametrize("asks", [False, True])
def test_checker_does_not_take_other_command_rules(slug: str, asks: bool) -> None:
    finding = _finding(COMMAND + slug, finding_type="command")
    original = _decide(_guard(finding), posture="approve", approve=True, asks=asks)
    beside = _decide(
        _guard(finding), posture="approve", approve=True, asks=asks, checker="Shell checker"
    )
    assert beside == original


@pytest.mark.parametrize("asks", [False, True])
def test_mixed_command_rules_need_an_owner_for_every_rule(asks: bool) -> None:
    findings = [_finding(COMMAND + slug) for slug in ("fetch-exec", "alias-escape")]
    chosen, _, events = _decide(
        _guard(*findings), posture="approve", approve=True, asks=asks, checker="Shell checker"
    )
    if asks:
        assert chosen is None
        assert events[0]["deferred_to"] == "Shell checker and Host prompt"
    else:
        assert isinstance(chosen, Approve)
        assert not events
    waived, _, waived_events = _decide(
        _guard(*findings),
        posture="approve",
        approve=True,
        checker="Shell checker",
        always={COMMAND + "alias-escape"},
    )
    assert waived is None
    assert waived_events[0]["deferred_to"] == "Shell checker"


class _CheckerOptions(TypedDict, total=False):
    posture: str
    approve: bool
    checker: str | None
    checker_raises: bool
    yolo: bool
    tool: str
    args: dict[str, object] | None


@pytest.mark.parametrize(
    "options,expected",
    [
        ({"posture": "block"}, Block),
        ({"yolo": True}, Block),
        ({"checker": None}, Approve),
        ({"checker_raises": True}, Approve),
        ({"tool": "process_manage"}, Approve),
        ({"tool": "execute_code"}, Approve),
        ({"args": {}}, Approve),
    ],
)
def test_checker_keeps_each_missing_condition(
    options: _CheckerOptions, expected: type[Block] | type[Approve]
) -> None:
    settings: _CheckerOptions = {"posture": "approve", "approve": True, "checker": "Checker"}
    settings.update(options)
    chosen, _, events = _decide(_guard(_finding(COMMAND + "fetch-exec")), **settings)
    assert isinstance(chosen, expected)
    assert all(event["event_type"] != "deferred" for event in events)


@pytest.mark.parametrize(
    "case", ["taint", "other", "pii", "degraded", "degraded_recorded", "hardline"]
)
def test_checker_does_not_bypass_other_protection(case: str) -> None:
    findings = [_finding(COMMAND + "fetch-exec")]
    if case == "other":
        findings.append(_finding("petasos.syntactic.injection.ignore-previous"))
    if case == "pii":
        findings.append(_finding("pii.email", finding_type="pii"))
    if case == "hardline":
        findings.append(_finding(COMMAND + "destructive-recursive"))
    chosen, _, events = _decide(
        _guard(*findings, degraded=case.startswith("degraded")),
        posture="approve",
        approve=True,
        checker="Checker",
        egress=True,
        namespaces=_NAMESPACES,
        store=_Store("mcp_bank_" if case == "taint" else None),
        recorded=case == "degraded_recorded",
    )
    assert isinstance(chosen, (Approve, Block))
    assert not any(event["event_type"] == "deferred" for event in events)


@pytest.mark.parametrize("tier", ["none", "tier1", "tier2", "tier3", None, "unknown"])
@pytest.mark.parametrize("judge", [CommandJudge.PERSON, CommandJudge.GUARDIAN])
def test_guardian_ownership_requires_a_readable_tier_below_tier1(
    tier: str | None, judge: CommandJudge
) -> None:
    finding = _finding("petasos.syntactic.command.fetch-exec", finding_type="command")
    decision, _, events = _decide(
        _guard(finding), posture="approve", approve=True, judge=judge, tier=tier, score=7.5
    )
    if judge is CommandJudge.PERSON or tier == "none":
        assert decision is None
        assert events[0]["deferred_to"] == (
            "Host prompt" if judge is CommandJudge.PERSON else "Host guardian"
        )
        assert events[0]["score"] == 7.5
        assert events[0]["tier"] == tier
    else:
        assert isinstance(decision, Approve)
        assert events == []


@pytest.mark.parametrize("tier", ["none", "tier1", None])
def test_an_upload_beside_another_finding_is_judged_like_the_other(tier: str | None) -> None:
    findings = [
        _finding(f"petasos.syntactic.command.{slug}", finding_type="command")
        for slug in ("credential-upload", "destructive-recursive")
    ]
    decision, _, _ = _decide(
        _guard(*findings), posture="approve", approve=True, judge=CommandJudge.GUARDIAN, tier=tier
    )
    assert (decision is None) is (tier == "none")
    alone, _, _ = _decide(
        _guard(findings[0]),
        posture="approve",
        approve=True,
        judge=CommandJudge.GUARDIAN,
        tier=tier,
    )
    assert (alone is None) is (tier is not None)


@pytest.mark.parametrize("tier", ["none", "tier1", "tier2", "tier3", None])
@pytest.mark.parametrize("slug", ["pipe-to-shell", "decode-exec", "fetch-exec"])
def test_loaded_checker_keeps_its_three_rules_at_every_tier(tier: str | None, slug: str) -> None:
    finding = _finding(f"petasos.syntactic.command.{slug}", finding_type="command")
    decision, _, events = _decide(
        _guard(finding),
        posture="approve",
        approve=True,
        judge=CommandJudge.GUARDIAN,
        checker="Tirith",
        tier=tier,
    )
    assert decision is None
    assert events[0]["deferred_to"] == "Tirith"
    assert events[0]["tier"] == tier


@pytest.mark.parametrize("tier", ["none", "tier1", None])
def test_mixed_checker_and_guardian_findings_need_both_owners(tier: str | None) -> None:
    fetch = _finding("petasos.syntactic.command.fetch-exec", finding_type="command")
    delete = _finding("petasos.syntactic.command.destructive-recursive", finding_type="command")
    decision, _, events = _decide(
        _guard(fetch, delete),
        posture="approve",
        approve=True,
        judge=CommandJudge.GUARDIAN,
        checker="Tirith",
        tier=tier,
    )
    if tier == "none":
        assert decision is None
        assert events[0]["deferred_to"] == "Tirith and Host guardian"
    else:
        assert isinstance(decision, Approve)
        assert events == []


@pytest.mark.parametrize("tier", ["none", "tier1", None])
@pytest.mark.parametrize("yolo", [False, True])
def test_host_refusal_stands_aside_without_a_petasos_ask(tier: str | None, yolo: bool) -> None:
    decision, _logs, events = _decide(
        _guard(_finding("petasos.syntactic.command.fetch-exec")),
        posture="approve",
        approve=True,
        judge=CommandJudge.REFUSED,
        tier=tier,
        yolo=yolo,
    )
    assert decision is None
    assert events[0]["host_refuses"] is True
