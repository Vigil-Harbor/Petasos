"""Activity outcomes require evidence from the same call."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from petasos.guard.guard import RISK_UNREAD
from petasos.hermes.dashboard.activity import ActivityQuery, read_event, read_page
from petasos.hermes.dashboard.errors import ApiError

if TYPE_CHECKING:
    from pathlib import Path


def _read(path: Path, rows: list[dict[str, Any]], **query: Any) -> dict[str, Any]:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return read_page(
        path, path.with_suffix(".rot"), key=None, verification="", query=ActivityQuery(**query)
    )


def _row(kind: str, **extra: Any) -> dict[str, Any]:
    return dict(event_type=kind, session_id="conversation", tool="terminal", timestamp=1, **extra)


@pytest.mark.parametrize("ids", [False, True])
def test_neighbor_block_cannot_supply_an_attempt_outcome(tmp_path: Path, ids: bool) -> None:
    attempt = _row("selfmod_attempt", scan_id="attempt")
    blocked = _row("quarantine", scan_id="other")
    if ids:
        attempt["tool_call_id"] = "first"
        blocked["tool_call_id"] = "second"
    page = _read(tmp_path / "events", [attempt, blocked])
    assert page["events"][1]["outcome"]["code"] == "outcome_unknown"
    assert "did not go through" not in page["events"][1]["outcome_note"]
    assert page["summary"]["blocked"] == 1


def test_a_refusal_answers_only_the_attempt_it_names(tmp_path: Path) -> None:
    rows = [
        _row("selfmod_attempt", scan_id="first"),
        _row("selfmod_attempt", scan_id="second"),
        _row("quarantine", scan_id="refusal", attempt="first"),
    ]
    page = _read(tmp_path / "events", rows)
    codes = {event["scan_id"]: event["outcome"]["code"] for event in page["events"]}
    assert codes == {
        "first": "attempt_blocked",
        "second": "outcome_unknown",
        "refusal": "blocked",
    }


def test_a_change_left_to_hermes_is_no_unknown_outcome(tmp_path: Path) -> None:
    rows = [_row("selfmod_attempt", scan_id="a"), _row("guardrail", decision="deferred")]
    page = _read(tmp_path / "events", rows)
    assert page["events"][1]["outcome"] == {"code": "recorded", "label": "Left for Hermes"}
    assert page["summary"]["finding"] is None


def test_an_unread_risk_state_is_not_blamed_on_warnings(tmp_path: Path) -> None:
    rows = [
        _row("selfmod_attempt", scan_id="a"),
        _row("block", attempt="a", tier="tier3", reason=RISK_UNREAD.reason),
    ]
    block, attempt = _read(tmp_path / "events", rows)["events"]
    for event in (block, attempt):
        assert "Petasos could not verify the conversation's risk state" in event["summary"]
        assert event["risk_block"] is False
    assert (block["outcome"]["code"], attempt["outcome"]["code"]) == ("blocked", "attempt_blocked")


def test_a_refused_upload_says_that_nobody_could_be_asked(tmp_path: Path) -> None:
    sent = _row(
        "quarantine",
        rule_id="petasos.syntactic.injection.credential-upload",
        reason="Sends a key or credential file to another machine: .env (curl).",
    )
    (plain,) = _read(tmp_path / "one", [sent])["events"]
    (alone,) = _read(tmp_path / "two", [{**sent, "decision": "unattended"}])["events"]
    assert "Nobody" not in plain["summary"]
    assert alone["summary"] == f"{plain['summary']} Nobody could be asked to approve it."


@pytest.mark.parametrize(
    "decision,code",
    [
        ("held", "attempt_asked"),
        ("covered", "approved"),
        ("once", "approved"),
        ("session", "approved"),
        ("blocked", "attempt_blocked"),
    ],
)
@pytest.mark.parametrize("ids", [False, True])
def test_guardrail_sequence_reports_its_decision(
    tmp_path: Path, decision: str, code: str, ids: bool
) -> None:
    rows = [_row("selfmod_attempt", scan_id="attempt"), _row("guardrail", decision=decision)]
    if ids:
        for row in rows:
            row["tool_call_id"] = "call"
    page = _read(tmp_path / "events", rows)
    attempt = page["events"][1]
    assert attempt["outcome"]["code"] == code
    assert ("did not go through" in attempt["outcome_note"]) == (decision == "blocked")
    if decision == "blocked":
        assert page["events"][0]["outcome"]["code"] == "blocked"
    if decision == "once":
        assert attempt["outcome"]["label"] == "Allowed once"


@pytest.mark.parametrize("answer", ["once", "session", "denied"])
def test_guardrail_answer_is_linked_by_rule_not_proximity(tmp_path: Path, answer: str) -> None:
    rule = "petasos.guardrail.1.conversation"
    rows = [
        _row("selfmod_attempt"),
        _row("guardrail", decision="held", rule_id=rule),
        _row("quarantine"),
        dict(
            event_type="guardrail",
            session_id="conversation",
            decision=answer,
            rule_id="plugin_rule:" + rule,
        ),
    ]
    page = _read(tmp_path / "events", rows)
    attempt = page["events"][-1]
    assert attempt["outcome"]["code"] == ("declined" if answer == "denied" else "approved")


@pytest.mark.parametrize(
    "bad",
    [
        dict(event_type=[]),
        dict(event_type="guardrail", decision="session", until=1e20),
        dict(event_type="guardrail", decision="session", until=float("inf")),
        dict(event_type="guardrail", decision="session", until=float("nan")),
    ],
)
@pytest.mark.parametrize("search", [None, "guardrail"])
def test_bad_record_is_skipped_without_losing_good_rows(
    tmp_path: Path, bad: dict[str, Any], search: str | None
) -> None:
    path = tmp_path / "events"
    page = _read(
        path,
        [dict(event_type="guardrail", decision="held", scan_id="good"), dict(bad, scan_id="bad")],
        text=search,
    )
    assert [row["scan_id"] for row in page["events"]] == ["good"]
    assert page["skipped_lines"] == 1
    with pytest.raises(ApiError) as caught:
        read_event(path, path.with_suffix(".rot"), "bad", key=None, verification="")
    assert caught.value.code == "not_found"


def test_deep_record_is_skipped(tmp_path: Path) -> None:
    path = tmp_path / "events"
    path.write_text(
        '{"event_type":"guardrail","reason":'
        + "[" * 600
        + "0"
        + "]" * 600
        + "}\n"
        + '{"event_type":"guardrail","decision":"held"}\n'
    )
    page = read_page(
        path, path.with_suffix(".rot"), key=None, verification="", query=ActivityQuery()
    )
    assert len(page["events"]) == 1
    assert page["skipped_lines"] == 1


def test_legacy_target_mismatch_cannot_borrow_a_block(tmp_path: Path) -> None:
    page = _read(
        tmp_path / "events",
        [
            _row("selfmod_attempt", reason="selfmod target: first"),
            _row("guardrail", decision="blocked", target="second"),
        ],
    )
    assert page["events"][-1]["outcome"]["code"] == "outcome_unknown"


def test_identified_call_can_pair_across_an_interleaved_call(tmp_path: Path) -> None:
    page = _read(
        tmp_path / "events",
        [
            _row("selfmod_attempt", tool_call_id="first"),
            _row("guardrail", decision="blocked", tool_call_id="second"),
            _row("guardrail", decision="covered", tool_call_id="first"),
        ],
    )
    assert page["events"][-1]["outcome"]["code"] == "approved"


def test_timeout_is_not_labelled_as_a_person_refusing(tmp_path: Path) -> None:
    page = _read(tmp_path / "events", [_row("guardrail", decision="denied", scope="timeout")])
    assert page["events"][0]["outcome"] == {"code": "declined", "label": "Approval timed out"}


@pytest.mark.parametrize(
    "choice,code",
    [("once", "approved"), ("session", "approved"), ("deny", "declined"), ("timeout", "declined")],
)
def test_real_enforcer_held_and_answered_sequence(tmp_path: Path, choice: str, code: str) -> None:
    from petasos.config.layers import resolve
    from petasos.config.secrets import Secrets
    from petasos.enforce import (
        ApprovalNotice,
        Approve,
        Enforcer,
        HostInfo,
        SettingsSnapshot,
        ToolCall,
    )
    from petasos.enforce.events import EventSpool

    path = tmp_path / "events"
    protected = tmp_path / "config.yaml"
    resolved = resolve({})
    enforcer = Enforcer(
        lambda: SettingsSnapshot(armed=True, config=resolved.config, secrets=Secrets(), token=1),
        host=HostInfo(
            approve_directive=True,
            protected_paths=lambda: frozenset({str(protected)}),
            redactor=lambda value, **_kw: value,
        ),
        events=EventSpool(str(path)),
    )
    enforcer.start()
    assert enforcer.settle(10)
    try:
        decision = enforcer.tool_call(
            ToolCall(
                tool="write_file",
                args={"path": str(protected), "content": "hello"},
                session="conversation",
            )
        )
        assert isinstance(decision, Approve)
        enforcer.approval_answered(
            ApprovalNotice(
                command="<write_file> (plugin approval rule)",
                session_id="conversation",
                pattern_key="plugin_rule:" + decision.rule_key,
                choice=choice,
                decided_by="human",
            )
        )
    finally:
        enforcer.close()
    page = read_page(
        path, path.with_suffix(".rot"), key=None, verification="", query=ActivityQuery()
    )
    attempt = next(row for row in page["events"] if row["event_type"] == "selfmod_attempt")
    assert attempt["outcome"]["code"] == code
    assert ("did not go through" in attempt["outcome_note"]) == (code == "declined")


def test_records_signed_with_an_earlier_key_are_unverified_and_unchanged(tmp_path: Path) -> None:
    from petasos.enforce.events import EventSpool, verification_key

    path = tmp_path / "events"
    spool = EventSpool(str(path), secret=b"earlier-key")
    assert spool.emit({"event_type": "guardrail", "decision": "held"})
    before = path.read_bytes()
    page = read_page(
        path,
        path.with_suffix(".rot"),
        key=verification_key(b"current-key"),
        verification="",
        query=ActivityQuery(),
    )
    assert page["events"][0]["integrity"]["status"] == "failed"
    assert "earlier key" in page["events"][0]["integrity"]["meaning"]
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "choice,code",
    [("once", "approved"), ("session", "approved"), ("deny", "declined"), ("timeout", "declined")],
)
def test_real_sequence_with_host_call_ids(tmp_path: Path, choice: str, code: str) -> None:
    """The records as a host that supplies call ids writes them, a second call interleaved."""
    from petasos.config.layers import resolve
    from petasos.config.secrets import Secrets
    from petasos.enforce import (
        ApprovalNotice,
        Approve,
        Enforcer,
        HostInfo,
        SettingsSnapshot,
        ToolCall,
    )
    from petasos.enforce.events import EventSpool

    path = tmp_path / "events"
    protected = tmp_path / "config.yaml"
    resolved = resolve({})
    enforcer = Enforcer(
        lambda: SettingsSnapshot(armed=True, config=resolved.config, secrets=Secrets(), token=1),
        host=HostInfo(
            approve_directive=True,
            protected_paths=lambda: frozenset({str(protected)}),
            redactor=lambda value, **_kw: value,
        ),
        events=EventSpool(str(path)),
    )
    enforcer.start()
    assert enforcer.settle(10)

    def write(call_id: str) -> ToolCall:
        return ToolCall(
            tool="write_file",
            args={"path": str(protected), "content": "hello"},
            session="conversation",
            tool_call_id=call_id,
            turn_id="turn-" + call_id,
        )

    try:
        first = enforcer.tool_call(write("call-1"))
        assert isinstance(first, Approve)
        notice = ApprovalNotice(
            command="<write_file> (plugin approval rule)",
            session_id="conversation",
            pattern_key="plugin_rule:" + first.rule_key,
            tool_call_id="call-1",
            turn_id="turn-call-1",
        )
        enforcer.approval_requested(notice)
        # Another attempt lands before the person answers the first.
        second = enforcer.tool_call(write("call-2"))
        assert isinstance(second, Approve)
        from dataclasses import replace

        enforcer.approval_answered(replace(notice, choice=choice, decided_by="human"))
    finally:
        enforcer.close()
    page = read_page(
        path, path.with_suffix(".rot"), key=None, verification="", query=ActivityQuery()
    )
    attempts = {
        row["tool_call_id"]: row
        for row in page["events"]
        if row["event_type"] == "selfmod_attempt"
    }
    assert attempts["call-1"]["outcome"]["code"] == code
    # The unanswered second attempt is still waiting; it must not borrow the answer.
    assert attempts["call-2"]["outcome"]["code"] not in {"approved", "declined", "outcome_unknown"}


def test_an_unanswered_host_prompt_is_not_a_person_refusing(tmp_path: Path) -> None:
    page = _read(
        tmp_path / "events",
        [dict(event_type="approval", phase="response", choice="timeout", session_id="c")],
    )
    assert page["events"][0]["outcome"] == {"code": "declined", "label": "Approval timed out"}
