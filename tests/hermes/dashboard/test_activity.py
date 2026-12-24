"""The activity reader against spools that are awkward on purpose."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

import pytest

from petasos.enforce.events import EventSpool, verification_key
from petasos.enforce.guardrail import _KIND_WORDS
from petasos.guard.bounds import _QUESTIONS
from petasos.hermes.dashboard import activity
from petasos.hermes.dashboard.activity import ActivityQuery, read_event, read_page
from petasos.hermes.dashboard.errors import ApiError
from petasos.hermes.dashboard.words import describe_event, kind_label, outcome

_OFF = "No session secret is set, so events are not signed and cannot be checked."


def _identity(value: str, **_kwargs: object) -> str:
    return value


def _rot(live: Path) -> Path:
    return Path(str(live) + ".rot")


def _page(
    live: Path,
    *,
    key: bytes | None = None,
    verification: str = _OFF,
    query: ActivityQuery | None = None,
    cursor: str | None = None,
    redactor: Callable[..., str] = _identity,
    max_bytes: int = 1_000_000,
) -> Any:
    return read_page(
        live,
        _rot(live),
        key=key,
        verification=verification,
        query=ActivityQuery() if query is None else query,
        cursor=cursor,
        redactor=redactor,
        max_bytes=max_bytes,
    )


def _emit(path: Path, events: list[dict[str, Any]], *, secret: bytes | None = None) -> None:
    spool = EventSpool(str(path), secret=secret)
    for event in events:
        assert spool.emit(event)


def test_pages_are_newest_first(tmp_path: Path) -> None:
    """A cursor walks backward and does not repeat an event."""
    live = tmp_path / "petasos-enforcement.jsonl"
    rows = [
        {"event_type": "quarantine", "tool": "terminal", "reason": f"n{i}", "rule_id": "r"}
        for i in range(5)
    ]
    _emit(live, rows)
    limited = ActivityQuery(limit=2)
    first = _page(live, query=limited)
    assert [event["reason"] for event in first["events"]] == ["n4", "n3"]
    second = _page(live, query=limited, cursor=first["next_cursor"])
    assert [event["reason"] for event in second["events"]] == ["n2", "n1"]
    assert first["integrity"]["mode"] == "off"
    assert "session secret" in first["integrity"]["reason"]


def test_a_rotated_spool_is_older_than_the_live_file(tmp_path: Path) -> None:
    """Events in the rotated sibling come after the live file."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(live, [{"event_type": "quarantine", "tool": "terminal", "reason": "old"}])
    rotated = Path(str(live) + ".rot")
    live.rename(rotated)
    _emit(live, [{"event_type": "quarantine", "tool": "terminal", "reason": "new"}])
    body = _page(live)
    assert [event["reason"] for event in body["events"]] == ["new", "old"]


def test_a_rotation_while_an_older_page_is_read_asks_for_a_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: the read of newer rows, for the answers in them, failed with a 500."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live, [{"event_type": "block", "tool": "write_file", "reason": str(i)} for i in range(6)]
    )
    first = _page(live, query=ActivityQuery(limit=2))
    newer = activity._newer

    def rotated_first(*args: Any) -> Any:
        live.replace(_rot(live))
        _emit(live, [{"event_type": "block", "tool": "write_file", "reason": "new"}])
        return newer(*args)

    monkeypatch.setattr(activity, "_newer", rotated_first)
    with pytest.raises(ApiError) as caught:
        _page(live, query=ActivityQuery(limit=2), cursor=first["next_cursor"])
    assert caught.value.code == "record_changed"
    assert "Refresh" in str(caught.value)


def test_a_truncated_cursor_starts_again(tmp_path: Path) -> None:
    """A cursor past the end of a shrunk file does not raise."""
    live = tmp_path / "petasos-enforcement.jsonl"
    rows = [{"event_type": "block", "tool": "write_file", "reason": str(i)} for i in range(4)]
    _emit(live, rows)
    limited = ActivityQuery(limit=2)
    first = _page(live, query=limited)
    live.write_text("", encoding="utf-8")
    again = _page(live, query=limited, cursor=first["next_cursor"])
    assert again["cursor_reset"] is True
    assert again["events"] == []


def test_corrupt_and_partial_lines_are_skipped(tmp_path: Path) -> None:
    """A bad line is counted, and a line without a newline is not a record yet."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(live, [{"event_type": "quarantine", "tool": "terminal", "reason": "kept"}])
    with live.open("a", encoding="utf-8") as handle:
        handle.write("this is not json\n")
        handle.write('{"event_type": "quarantine", "reason": "partial"}')
    body = _page(live)
    assert [event["reason"] for event in body["events"]] == ["kept"]
    assert body["skipped_lines"] == 1


def test_a_large_spool_is_not_read_whole(tmp_path: Path) -> None:
    """The newest event is returned from a byte cap smaller than the file."""
    live = tmp_path / "petasos-enforcement.jsonl"
    rows = [
        {"event_type": "quarantine", "tool": "terminal", "reason": f"row-{i:04d}"}
        for i in range(40)
    ]
    _emit(live, rows)
    assert live.stat().st_size > 2000
    body = _page(live, query=ActivityQuery(limit=5), max_bytes=600)
    assert body["complete"] is False
    assert body["events"]
    assert body["events"][0]["reason"] == "row-0039"


def test_filters_and_summary(tmp_path: Path) -> None:
    """Kind, tool, and time filters apply to the page and to the counts."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {"event_type": "quarantine", "tool": "terminal", "severity": "high", "timestamp": 10},
            {"event_type": "bypassed_disarmed", "tool": "read_file", "timestamp": 20},
            {"event_type": "quarantine", "tool": "terminal", "severity": "high", "timestamp": 30},
        ],
    )
    query = ActivityQuery(kind="quarantine", tool="terminal", since=15, until=40)
    page = _page(live, query=query)
    assert len(page["events"]) == 1
    assert page["events"][0]["timestamp"] == 30
    summary = read_page(live, Path(str(live) + ".rot"), key=None, verification=_OFF, query=query)[
        "summary"
    ]
    assert summary["total"] == 1
    assert summary["blocked"] == 1
    assert summary["by_kind"] == {"quarantine": 1}
    assert page["options"]["total"] == 2


def test_a_signed_event_verifies_and_a_tampered_one_does_not(tmp_path: Path) -> None:
    """The reader checks the spool signature and does not need the process-wide key."""
    live = tmp_path / "petasos-enforcement.jsonl"
    secret = b"sandbox-session-secret"
    _emit(
        live,
        [{"event_type": "quarantine", "tool": "terminal", "reason": "signed"}],
        secret=secret,
    )
    key = verification_key(secret)
    assert key is not None
    good = _page(live, key=key, verification="")
    assert good["events"][0]["integrity"]["status"] == "verified"
    assert good["integrity"]["mode"] == "verified"
    assert good["integrity"]["label"] == "1 signature verified"
    assert "cannot show whether other entries were deleted" in good["integrity"]["limit"]
    assert good["integrity"]["limit_label"]
    raw = live.read_text(encoding="utf-8")
    live.write_text(raw.replace("signed", "edited"), encoding="utf-8")
    bad = _page(live, key=key, verification="")
    assert bad["events"][0]["integrity"]["status"] == "failed"
    assert bad["integrity"]["mode"] == "failed"


def test_one_event_and_a_missing_one(tmp_path: Path) -> None:
    """A scan id returns that record. An unknown id is an error."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(live, [{"event_type": "tier3", "tool": "terminal", "scan_id": "e-known"}])
    found = read_event(
        live,
        Path(str(live) + ".rot"),
        "e-known",
        key=None,
        verification=_OFF,
        redactor=_identity,
    )
    assert found["event"]["scan_id"] == "e-known"
    assert "highest risk" in found["event"]["summary"]
    with pytest.raises(ApiError) as caught:
        read_event(
            live,
            _rot(live),
            "e-missing",
            key=None,
            verification=_OFF,
            redactor=_identity,
        )
    assert caught.value.status == 404


def test_a_destructive_command_is_described_in_plain_words(tmp_path: Path) -> None:
    """The summary sentence names a recursive delete without requiring the front end to."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {
                "event_type": "quarantine",
                "tool": "terminal",
                "rule_id": "petasos.syntactic.command.destructive-recursive",
                "reason": "rm -rf /var",
            }
        ],
    )
    body = _page(live)
    summary = "Blocked a shell command that would delete files recursively."
    assert body["events"][0]["summary"] == summary


def test_redaction_hides_a_secret_in_the_reason(tmp_path: Path) -> None:
    """Content fields go through the redactor. The scan id does not."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {
                "event_type": "quarantine",
                "tool": "terminal",
                "reason": "token sk-secret",
                "scan_id": "e-1",
            }
        ],
    )

    def _mask(value: str, **_kwargs: object) -> str:
        return value.replace("sk-secret", "[hidden]")

    body = _page(live, redactor=_mask)
    assert body["events"][0]["reason"] == "token [hidden]"
    assert body["events"][0]["scan_id"] == "e-1"
    dumped = json.dumps(body)
    assert "sk-secret" not in dumped


def test_each_event_says_what_was_done_in_words(tmp_path: Path) -> None:
    """Every event carries an outcome, a plain kind name, and what its rule looks for."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {
                "event_type": "quarantine",
                "tool": "write_file",
                "rule_id": "petasos.syntactic.injection.ignore-previous",
                "severity": "HIGH",
            },
            {
                "event_type": "approval",
                "phase": "request",
                "tool": "terminal",
                "rule_id": "plugin_rule:petasos.syntactic.command.fetch-exec",
            },
            {
                "event_type": "approval",
                "phase": "response",
                "choice": "deny",
                "tool": "terminal",
                "rule_id": "plugin_rule:petasos.syntactic.command.fetch-exec",
            },
            {"event_type": "bypassed_disarmed", "tool": "terminal"},
            {"event_type": "block", "tool": "write_file", "tier": "tier2"},
        ],
    )
    events = _page(live)["events"]
    tier2, paused, answered, asked, blocked = events
    assert blocked["outcome"] == {"code": "blocked", "label": "Blocked"}
    assert blocked["kind_label"] == "Blocked tool call"
    assert blocked["summary"] == (
        "Blocked an attempt to write a file that contained hidden instructions."
    )
    assert "write_file" not in blocked["summary"]
    assert blocked["tool"] == "write_file"
    assert blocked["rule_sentence"].startswith("Looks for text that tells the agent to ignore")
    assert asked["outcome"]["code"] == "asked"
    assert asked["summary"] == "Asked a person before letting the agent run a shell command."
    assert asked["rule_sentence"] == "Looks for a command that downloads a script and runs it."
    assert answered["outcome"]["code"] == "declined"
    assert answered["summary"] == "A person did not let the agent run a shell command."
    assert paused["summary"].startswith("Let the agent run a shell command unchecked")
    assert paused["outcome"]["code"] == "allowed"
    assert paused["rule_sentence"] == ""
    assert tier2["summary"].endswith("warning signs in this conversation had added up.")
    assert tier2["risk_block"] is True
    assert blocked["risk_block"] is False


def _assert_figures_sum(summary: dict[str, Any]) -> None:
    assert sum(figure["count"] for figure in summary["figures"]) == summary["total"]
    assert all(figure["code"] != "outcome_unknown" for figure in summary["figures"])


def test_outcome_figures_add_up_for_a_mix_and_name_a_missing_severity(tmp_path: Path) -> None:
    """Every event is in one figure, and a dash is not a severity."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {
                "event_type": "quarantine",
                "severity": "HIGH",
                "rule_id": "petasos.syntactic.injection.ignore-previous",
            },
            {"event_type": "block", "tier": "tier2", "tool": "write_file"},
            {
                "event_type": "approval",
                "phase": "request",
                "rule_id": "plugin_rule:petasos.syntactic.command.fetch-exec",
                "tool": "terminal",
            },
            {"event_type": "bypassed_disarmed", "tool": "terminal"},
            {"event_type": "ingest_flagged", "severity": "medium", "rule_id": "r"},
            {
                "event_type": "selfmod_attempt",
                "rule_id": "petasos.selfmod.config-write",
                "severity": "critical",
                "tool": "write_file",
                "session_id": "calm",
            },
            {"event_type": "quarantine", "tool": "read_file", "session_id": "other"},
        ],
    )
    summary = read_page(live, _rot(live), key=None, verification=_OFF, query=ActivityQuery())[
        "summary"
    ]
    _assert_figures_sum(summary)
    assert summary["total"] == 7
    finding = summary["finding"]
    assert finding is not None
    assert finding["count"] == 1
    assert finding["action"] == "Review current settings"
    assert "cannot show whether a change took effect" in finding["sentence"]
    other = next(figure for figure in summary["figures"] if figure["code"] == "other")
    assert other["outcomes"] == ["outcome_unknown"]
    page = _page(live)
    labels = {event["event_type"]: event["severity_label"] for event in page["events"]}
    assert labels["block"] == "Conversation risk"
    assert labels["approval"] == "Not recorded"
    assert labels["bypassed_disarmed"] == "No rule"
    quarantine = next(event for event in page["events"] if event.get("severity") == "HIGH")
    assert quarantine["severity_label"] == "High"
    attempt = next(event for event in page["events"] if event["event_type"] == "selfmod_attempt")
    assert attempt["review_action"] == "Review current settings"


def test_outcome_figures_add_up_for_an_arbitrary_mix(tmp_path: Path) -> None:
    """A second mix, with no guardrail finding, still partitions the total."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {"event_type": "tier3", "tool": "terminal"},
            {"event_type": "approval", "phase": "response", "choice": "deny"},
            {"event_type": "ingest_unscanned", "tool": "web_extract"},
            {"event_type": "cold_start_degraded", "tool": "terminal"},
        ],
    )
    summary = read_page(live, _rot(live), key=None, verification=_OFF, query=ActivityQuery())[
        "summary"
    ]
    _assert_figures_sum(summary)
    assert summary["finding"] is None
    assert summary["total"] == 4
    codes = {figure["code"] for figure in summary["figures"]}
    assert "stopped" in codes
    assert "declined" in codes
    assert "unchecked" in codes
    assert "degraded" in codes


def test_a_call_let_through_without_a_check_is_listed_as_not_checked(tmp_path: Path) -> None:
    """Filtering for unchecked calls finds the call nothing looked at."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {"event_type": "passed_unchecked", "tool": "terminal"},
            {"event_type": "settings_changed", "origin": "dashboard"},
        ],
    )
    page = read_page(
        live,
        _rot(live),
        key=None,
        verification=_OFF,
        query=ActivityQuery(outcomes=("unchecked",)),
    )
    assert [event["event_type"] for event in page["events"]] == ["passed_unchecked"]


@pytest.mark.parametrize("kind", ["init_failed", "cold_start_degraded"])
def test_a_start_up_marker_does_not_claim_a_check_ran(kind: str) -> None:
    """The marker is written before the scan, and a read-only tool is not scanned at all."""
    event = {"event_type": kind, "tool": "read_file"}
    said = " ".join((describe_event(event), outcome(event)["label"], kind_label(kind))).lower()
    assert "basic checks" not in said
    assert "extra checks" in said


@pytest.mark.parametrize("kind", ["init_failed", "cold_start_degraded"])
@pytest.mark.parametrize("tool", ["browser_click", "write_file", ""])
def test_a_start_up_marker_does_not_claim_the_call_ran(kind: str, tool: str) -> None:
    """The marker comes before the decision, and the same call can then be blocked."""
    assert describe_event({"event_type": kind, "tool": tool}).startswith("The agent tried to ")


@pytest.mark.parametrize("kind", ["passed_unchecked", "ingest_unscanned"])
def test_an_incomplete_check_is_not_called_no_check(kind: str) -> None:
    """The basic checks can have finished when a slower one did not."""
    event = {"event_type": kind, "tool": "read_file"}
    assert outcome(event)["label"] == "Not fully checked"
    assert "Could not fully check" in describe_event(event)
    assert "without a check" not in kind_label(kind)
    assert "unmarked" not in describe_event(event)


def test_a_deferred_command_says_hermes_will_ask(tmp_path: Path) -> None:
    """Standing aside is its own outcome, and a delete rule does not call it a block."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {
                "event_type": "deferred",
                "tool": "terminal",
                "severity": "high",
                "rule_id": "petasos.syntactic.command.destructive-recursive",
                "reason": "recursive delete",
            }
        ],
    )
    page = _page(live)
    event = page["events"][0]
    assert event["outcome"] == {"code": "deferred", "label": "Hermes will ask"}
    assert event["kind_label"] == "Left for Hermes to ask"
    assert event["summary"].startswith("Recorded a dangerous command")
    assert "Blocked" not in event["summary"]
    assert event["risk_block"] is False
    summary = read_page(live, _rot(live), key=None, verification=_OFF, query=ActivityQuery())[
        "summary"
    ]
    assert summary["blocked"] == 0
    assert summary["by_outcome"] == {"deferred": 1}
    figure = next(row for row in summary["figures"] if row["code"] == "deferred")
    assert figure["label"] == "Left for another check"
    assert figure["count"] == 1


def test_summary_breaks_counts_down_for_filters(tmp_path: Path) -> None:
    """The summary lists tools, conversations and outcomes, and folds severity case."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {
                "event_type": "quarantine",
                "tool": "terminal",
                "session_id": "a",
                "severity": "HIGH",
            },
            {
                "event_type": "quarantine",
                "tool": "write_file",
                "session_id": "b",
                "severity": "high",
            },
            {"event_type": "ingest_flagged", "tool": "web_extract", "session_id": "a"},
        ],
    )
    summary = read_page(live, _rot(live), key=None, verification=_OFF, query=ActivityQuery())[
        "summary"
    ]
    assert summary["by_severity"] == {"high": 2}
    assert summary["by_tool"] == {"terminal": 1, "write_file": 1, "web_extract": 1}
    assert summary["by_session"] == {"a": 2, "b": 1}
    assert summary["by_outcome"] == {"blocked": 2, "flagged": 1}
    assert summary["kind_labels"] == {
        "quarantine": "Blocked tool call",
        "ingest_flagged": "Tool result flagged",
    }
    page = _page(live, query=ActivityQuery(severity="high"))
    assert len(page["events"]) == 2


def _selfmod(session: str) -> dict[str, Any]:
    return {
        "event_type": "selfmod_attempt",
        "tool": "write_file",
        "session_id": session,
        "tool_call_id": session,
        "severity": "critical",
        "rule_id": "petasos.selfmod.config-write",
        "reason": "selfmod target: ~/.hermes/config.yaml",
    }


def test_a_guardrail_change_says_whether_the_call_was_stopped(tmp_path: Path) -> None:
    """Recording the attempt is not stopping it: the event after it for the same call decides."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            _selfmod("calm"),
            {"event_type": "quarantine", "tool": "read_file", "session_id": "calm"},
            _selfmod("hot"),
            {
                "event_type": "block",
                "tier": "tier2",
                "tool": "write_file",
                "session_id": "hot",
                "tool_call_id": "hot",
            },
        ],
    )
    events = _page(live)["events"]
    by_session = {
        event["session_id"]: event for event in events if event["event_type"] == "selfmod_attempt"
    }
    hot = by_session["hot"]
    assert hot["outcome"] == {"code": "attempt_blocked", "label": "Blocked"}
    assert "warning signs in this conversation had added up" in hot["summary"]
    assert hot["target"] == "~/.hermes/config.yaml"
    assert hot["risk_block"] is True
    calm = by_session["calm"]
    assert calm["outcome"] == {"code": "outcome_unknown", "label": "Outcome not known"}
    assert calm["summary"].startswith("Recorded an attempt to change")
    assert calm["risk_block"] is False
    assert "cannot show whether the change took effect" in calm["outcome_note"]
    counts = read_page(live, _rot(live), key=None, verification=_OFF, query=ActivityQuery())[
        "summary"
    ]["by_outcome"]
    assert counts["outcome_unknown"] == 1
    assert counts["blocked"] == 2
    assert counts["attempt_blocked"] == 1


def test_a_guardrail_decision_has_its_own_sentence(tmp_path: Path) -> None:
    """New decisions say what happened. An old attempt with no follower has an unknown outcome."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            _selfmod("refused"),
            {
                "event_type": "guardrail",
                "decision": "refused",
                "tool": "write_file",
                "session_id": "refused",
                "tool_call_id": "refused",
                "kind": "settings",
            },
            _selfmod("asked"),
            {
                "event_type": "guardrail",
                "decision": "held",
                "tool": "write_file",
                "session_id": "asked",
                "tool_call_id": "asked",
            },
            {
                "event_type": "settings_changed",
                "paths": ["tools.self_change"],
                "approval_live": False,
                "session_id": "ops",
            },
        ],
    )
    events = _page(live)["events"]

    def attempt(session: str) -> dict[str, Any]:
        found: dict[str, Any] = next(
            event
            for event in events
            if event["session_id"] == session and event["event_type"] == "selfmod_attempt"
        )
        return found

    refused = attempt("refused")
    asked = attempt("asked")
    assert refused["outcome"]["code"] == "attempt_blocked"
    assert "did not let the agent change its own guardrails" in refused["summary"]
    assert "impossible" not in refused["summary"].casefold()
    assert asked["outcome"]["label"] == "Asked a person"
    changed = next(event for event in events if event["event_type"] == "settings_changed")
    assert "When the agent tries to change its own guardrails" in changed["summary"]
    assert changed["summary"].startswith("Changed ")
    assert "does not say who made this change" in changed["summary"]
    assert changed["review_action"] == "Review current settings"
    assert "attack" not in changed["summary"].casefold()


@pytest.mark.parametrize(
    ("event", "said"),
    [
        ({"paths": ["enabled"], "values": {"enabled": False}}, "Paused protection."),
        ({"paths": ["enabled"], "values": {"enabled": True}}, "Turned protection back on."),
        ({"paths": ["enabled"]}, "Changed "),
        ({"paths": ["not.a.setting"], "values": {"not.a.setting": "x"}}, "not.a.setting"),
        ({"paths": []}, "Changed the settings."),
        ({"paths": "enabled", "values": 3}, "Changed the settings."),
        (
            {"paths": ["tools.self_change"], "values": {"tools.self_change": "never"}},
            "guardrails” to “",
        ),
        (
            {"paths": ["rules.suppress", "tools.exempt", "tools.aliases", "tools.enabled"]},
            "and 1 more",
        ),
    ],
)
def test_a_settings_change_says_what_changed_in_words(event: dict[str, Any], said: str) -> None:
    assert said in describe_event({"event_type": "settings_changed", **event})


def test_an_unanswered_request_is_not_a_person_refusing() -> None:
    event = {"event_type": "approval", "phase": "response", "tool": "terminal"}
    timed_out = describe_event({**event, "choice": "timeout"})
    assert "Nobody answered" in timed_out
    assert "did not let" not in timed_out
    assert "did not let" in describe_event({**event, "choice": "deny"})


def test_an_unchecked_call_says_how_many_it_stands_for() -> None:
    """The enforcer writes one entry per interval, with the conversation's running count."""
    event = {"event_type": "bypassed_disarmed", "tool": "terminal"}
    assert "41" in describe_event({**event, "bypassed_count": 41})
    assert "unchecked call" not in describe_event({**event, "bypassed_count": 1})


def test_search_finds_an_event_by_id_start_or_words(tmp_path: Path) -> None:
    """``q`` matches the start of an event id, or the event's sentence and fields."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            {"event_type": "quarantine", "tool": "terminal", "session_id": "ops-1"},
            {"event_type": "approval", "phase": "request", "tool": "send_message"},
        ],
    )
    every = _page(live)["events"]
    wanted = every[1]["scan_id"]
    by_id = _page(live, query=ActivityQuery(text=wanted[:8]))["events"]
    assert [event["scan_id"] for event in by_id] == [wanted]
    by_word = _page(live, query=ActivityQuery(text="SHELL COMMAND"))["events"]
    assert [event["tool"] for event in by_word] == ["terminal"]
    assert _page(live, query=ActivityQuery(text="nothing like this"))["events"] == []


def test_each_event_says_what_its_signature_proves(tmp_path: Path) -> None:
    """A verified signature covers this entry and says it cannot show a deletion."""
    live = tmp_path / "petasos-enforcement.jsonl"
    secret = b"s" * 32
    _emit(live, [{"event_type": "quarantine", "tool": "terminal"}], secret=secret)
    signed = _page(live, key=verification_key(secret), verification="")["events"][0]
    assert signed["integrity"]["status"] == "verified"
    assert "cannot show whether other entries were deleted" in signed["integrity"]["meaning"]
    unsigned = _page(live)["events"][0]
    assert unsigned["integrity"]["status"] == "off"
    assert unsigned["integrity"]["meaning"].startswith("Not checked")
    assert "cannot tell" in unsigned["integrity"]["meaning"]


def test_the_blocked_count_agrees_with_the_rows_it_sits_above(tmp_path: Path) -> None:
    """A search can match a blocked attempt without the block written for the same call.

    The attempt still counts as one blocked call; when both match, the call counts once.
    """
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            _selfmod("calm"),
            {"event_type": "quarantine", "tool": "read_file", "session_id": "calm"},
            _selfmod("hot"),
            {
                "event_type": "block",
                "tier": "tier2",
                "tool": "write_file",
                "session_id": "hot",
                "tool_call_id": "hot",
            },
        ],
    )

    def counted(query: ActivityQuery) -> tuple[int, int, list[str]]:
        summary = read_page(live, _rot(live), key=None, verification=_OFF, query=query)["summary"]
        rows = _page(live, query=query)["events"]
        assert summary["total"] == len(rows)
        return summary["total"], summary["blocked"], [row["outcome"]["label"] for row in rows]

    total, blocked, labels = counted(ActivityQuery(text="settings"))
    assert total == 2
    assert labels.count("Blocked") == 1
    assert blocked == 1
    total, blocked, labels = counted(ActivityQuery())
    assert total == 4
    assert blocked == 2
    total, blocked, labels = counted(ActivityQuery(session="hot"))
    assert (total, blocked) == (2, 1)


def test_an_outcome_filter_applies_to_the_page_and_the_counts(tmp_path: Path) -> None:
    """Filtering by outcome happens in the reader, so paging and counts agree with it."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(
        live,
        [
            _selfmod("calm"),
            {"event_type": "quarantine", "tool": "read_file", "session_id": "calm"},
            _selfmod("hot"),
            {
                "event_type": "block",
                "tier": "tier2",
                "tool": "write_file",
                "session_id": "hot",
                "tool_call_id": "hot",
            },
            {"event_type": "bypassed_disarmed", "tool": "terminal", "session_id": "calm"},
        ],
    )
    query = ActivityQuery(outcomes=("outcome_unknown",))
    page = _page(live, query=query)
    assert [event["outcome"]["code"] for event in page["events"]] == ["outcome_unknown"]
    summary = read_page(live, _rot(live), key=None, verification=_OFF, query=query)["summary"]
    assert (summary["total"], summary["blocked"]) == (1, 0)
    blocked = ActivityQuery(outcomes=("blocked", "stopped", "attempt_blocked"))
    summary = read_page(live, _rot(live), key=None, verification=_OFF, query=blocked)["summary"]
    assert (summary["total"], summary["blocked"]) == (3, 2)


def test_a_tool_petasos_cannot_name_keeps_its_id_in_the_sentence() -> None:
    """Known tools are named by what the agent tried to do; others by their id."""
    from petasos.hermes.dashboard.words import describe_event

    known = describe_event({"event_type": "quarantine", "tool": "send_message"})
    assert known == "Blocked an attempt to send a message."
    unknown = describe_event({"event_type": "quarantine", "tool": "mcp_lookup"})
    assert unknown == "Blocked a mcp_lookup call."
    flagged = describe_event(
        {
            "event_type": "ingest_flagged",
            "tool": "web_extract",
            "rule_id": "petasos.syntactic.injection.ignore-previous",
        }
    )
    assert flagged == "Warned the agent that a web page it read contained hidden instructions."


def test_a_key_the_agent_handled_is_not_called_a_hidden_instruction(tmp_path: Path) -> None:
    """A key or token is noted where it is read or used, and stops only a call that sends it."""
    live = tmp_path / "events.jsonl"
    rule = "petasos.syntactic.credential.access-token"
    _emit(
        live,
        [
            {"event_type": "noticed_in_call", "tool": "terminal", "rule_id": rule},
            {"event_type": "noticed_in_result", "tool": "read_file", "rule_id": rule},
            {"event_type": "quarantine", "tool": "send_message", "rule_id": rule},
            {"event_type": "notices_added_up", "tool": "web_search"},
        ],
    )
    rows = {event["tool"]: event for event in _page(live)["events"]}
    used, read, sent, many = (
        rows[tool] for tool in ("terminal", "read_file", "send_message", "web_search")
    )
    assert "a key, token or password" in used["summary"]
    assert "not stop" in used["summary"]
    assert "a file it read contains what looks like a key" in read["summary"]
    assert "a key, token or password" in sent["summary"]
    assert sent["outcome"]["code"] == "blocked"
    assert many["outcome"] == {"code": "noticed", "label": "Told the agent"}
    for event in (used, read, sent):
        assert "hidden instruction" not in event["summary"]
        assert event["rule_sentence"] == "Looks for access tokens and API keys."


@pytest.mark.parametrize("tool", ["mcp__acme__write_file", "Write_File", "PATCH"])
def test_a_file_write_is_known_by_any_name_hermes_gives_it(tmp_path: Path, tool: str) -> None:
    """The live check withholds the notice for these too, so the row must not say it was given."""
    live = tmp_path / "events.jsonl"
    rule = "petasos.syntactic.injection.ignore-previous"
    _emit(live, [{"event_type": "noticed_in_call", "tool": tool, "rule_id": rule}])
    assert "not usually told" in _page(live)["events"][0]["summary"]


def test_a_notice_is_told_apart_from_a_flag_and_from_a_stop(tmp_path: Path) -> None:
    """A weak sign of a hidden instruction says it stopped nothing and may be wrong."""
    live = tmp_path / "events.jsonl"
    rule = "petasos.syntactic.injection.ignore-previous"
    _emit(
        live,
        [
            {"event_type": "noticed_in_call", "tool": "write_file", "rule_id": rule},
            {"event_type": "noticed_in_result", "tool": "read_file", "rule_id": rule},
            {"event_type": "noticed_in_call", "tool": "terminal", "rule_id": rule},
        ],
    )
    page = _page(live)
    rows = {event["tool"]: event for event in page["events"]}
    saved, result, command = (rows[tool] for tool in ("write_file", "read_file", "terminal"))
    for call in (saved, command):
        assert "did not stop" in call["summary"]
    # Hermes reads what a file write returns, so the agent gets no notice in it.
    assert "not usually told" in saved["summary"]
    assert "The agent is told" in command["summary"]
    assert "protection is still on" in command["summary"]
    assert "a file it read may contain" in result["summary"]
    assert "sometimes wrong" in result["summary"]
    assert {event["severity_label"] for event in rows.values()} == {"Notice"}
    assert {event["outcome"]["code"] for event in rows.values()} == {"noticed"}
    assert not any("event_type" in event["kind_label"] for event in rows.values())
    figure = next(row for row in page["summary"]["figures"] if row["code"] == "noticed")
    assert figure["count"] == 3
    _assert_figures_sum(page["summary"])


def test_deferred_activity_names_the_checker(tmp_path: Path) -> None:
    live = tmp_path / "events.jsonl"
    _emit(live, [{"event_type": "deferred", "tool": "terminal", "deferred_to": "Tirith"}])
    event = _page(live)["events"][0]
    assert "Tirith" in event["summary"]
    assert event["outcome"] == {"code": "deferred", "label": "Left for Tirith"}
    assert event["kind_label"] == "Left for Tirith"
    assert "risk score is unchanged" in event["summary"]


def test_a_summary_splits_into_a_headline_and_its_explanation() -> None:
    """A list row carries the first sentence; a setting path's dot does not end it."""
    from petasos.hermes.dashboard.words import headline_of

    assert headline_of("Asked a person before letting the agent run a shell command.") == (
        "Asked a person before letting the agent run a shell command.",
        "",
    )
    assert headline_of(
        "Changed tools.self_change. No approval for a guardrail change was live."
    ) == (
        "Changed tools.self_change.",
        "No approval for a guardrail change was live.",
    )


def test_a_record_that_cannot_be_read_is_an_error_and_a_missing_one_is_empty(
    tmp_path: Path,
) -> None:
    """Only a record that is absent may be reported as holding nothing."""
    live = tmp_path / "petasos-enforcement.jsonl"
    rotated = tmp_path / "petasos-enforcement.jsonl.1"

    def page() -> dict[str, Any]:
        return read_page(live, rotated, key=None, verification="off", query=ActivityQuery())

    assert page()["events"] == []

    # A directory where the record should be can be stat'ed but not read.
    live.mkdir()
    (live / "placeholder").write_text("x", encoding="utf-8")
    with pytest.raises(ApiError):
        page()


@pytest.mark.parametrize("max_bytes", [3, 4, 1_000_000])
def test_a_rotated_record_that_is_not_a_file_is_an_error(tmp_path: Path, max_bytes: int) -> None:
    """Also when the live record uses up the whole read budget."""
    live = tmp_path / "petasos-enforcement.jsonl"
    live.write_bytes(b"{}\n")
    _rot(live).mkdir()
    (_rot(live) / "placeholder").write_text("x", encoding="utf-8")
    with pytest.raises(ApiError):
        _page(live, max_bytes=max_bytes)


def test_an_entry_without_a_signature_is_unsigned_not_changed(tmp_path: Path) -> None:
    """Only a signature that does not match is evidence of a change."""
    live = tmp_path / "petasos-enforcement.jsonl"
    secret = b"s" * 32
    _emit(live, [{"event_type": "quarantine", "tool": "terminal", "reason": "old"}])
    _emit(live, [{"event_type": "quarantine", "tool": "terminal", "reason": "new"}], secret=secret)
    key = verification_key(secret)
    body = _page(live, key=key, verification="")
    by_reason = {event["reason"]: event["integrity"]["status"] for event in body["events"]}
    assert by_reason == {"old": "unsigned", "new": "verified"}
    assert body["integrity"]["mode"] == "verified"
    assert body["integrity"]["failed"] == 0
    assert body["integrity"]["unsigned"] == 1
    assert body["integrity"]["label"] == "1 signature verified, 1 without a signature"


def test_first_page_figures_and_older_rows_share_the_append_boundary(tmp_path: Path) -> None:
    """A backdated append cannot enter the original rows or their signature figures."""
    live = tmp_path / "events.jsonl"
    secret = b"activity-boundary-key"
    _emit(
        live,
        [{"event_type": "quarantine", "timestamp": i, "reason": str(i)} for i in range(5)],
        secret=secret,
    )
    query = ActivityQuery(limit=2)
    first = _page(live, query=query, key=verification_key(secret))
    summary = first["summary"]
    assert first["version"] == 2
    assert summary["total"] == summary["integrity"]["checked"] == 5
    assert summary["complete"] is True
    assert first["options"]["total"] == 5
    _emit(
        live,
        [{"event_type": "bypassed_disarmed", "timestamp": 0, "reason": "later"}],
        secret=secret,
    )
    events = first["events"][:]
    cursor = first["next_cursor"]
    while cursor:
        older = _page(live, query=query, cursor=cursor, key=verification_key(secret))
        assert older["cursor_reset"] is False
        assert older["summary"] is None
        assert older["options"] is None
        events.extend(older["events"])
        cursor = older["next_cursor"]
    assert [event["reason"] for event in events] == ["4", "3", "2", "1", "0"]
    assert len(events) == summary["total"]
    assert all(event["integrity"]["status"] == "verified" for event in events)
    assert _page(live)["summary"]["total"] == 6


def test_unreadable_lines_belong_to_exactly_one_consumed_page(tmp_path: Path) -> None:
    """Corrupt lines before, between and after rows add up across both files."""
    live = tmp_path / "events.jsonl"
    for path, start in ((_rot(live), 0), (live, 4)):
        path.write_text(
            "bad oldest\n"
            + "".join(
                json.dumps({"event_type": "quarantine", "reason": str(i)}) + "\nbad between\n"
                for i in range(start, start + 4)
            )
        )
    chunks = [_page(live, query=ActivityQuery(limit=2))]
    while chunks[-1]["next_cursor"]:
        chunks.append(_page(live, query=ActivityQuery(limit=2), cursor=chunks[-1]["next_cursor"]))
    assert sum(chunk["skipped_lines"] for chunk in chunks) == 10
    assert sum(len(chunk["events"]) for chunk in chunks) == 8
    assert chunks[0]["summary"]["total"] == 8
    assert chunks[-1]["complete"] is True


def test_rotation_to_a_larger_file_resets_the_entire_reading(tmp_path: Path) -> None:
    """An inode replacement invalidates the cursor even when every offset still fits."""
    live = tmp_path / "events.jsonl"
    _emit(live, [{"event_type": "quarantine", "reason": f"old-{i}"} for i in range(4)])
    first = _page(live, query=ActivityQuery(limit=2))
    live.rename(_rot(live))
    _emit(live, [{"event_type": "quarantine", "reason": f"new-{i}"} for i in range(8)])
    reset = _page(live, query=ActivityQuery(limit=2), cursor=first["next_cursor"])
    assert reset["cursor_reset"] is True
    assert [event["reason"] for event in reset["events"]] == ["new-7", "new-6"]
    assert reset["summary"]["total"] == 12


def test_bounded_figures_are_explicitly_partial_and_corrupt_only_pages_advance(
    tmp_path: Path,
) -> None:
    """A bounded request cannot promote a recent-only count to a complete one."""
    live = tmp_path / "events.jsonl"
    _emit(live, [{"event_type": "quarantine", "reason": str(i)} for i in range(8)])
    with live.open("a") as handle:
        handle.write("bad line\n" * 80)
    first = _page(live, query=ActivityQuery(limit=2), max_bytes=100)
    assert first["summary"]["complete"] is False
    assert first["options"]["complete"] is False
    assert first["summary"]["total"] == 0
    assert first["next_cursor"]
    assert first["skipped_lines"] > 0
    pages = [first]
    while pages[-1]["next_cursor"]:
        pages.append(
            _page(
                live, query=ActivityQuery(limit=2), max_bytes=600, cursor=pages[-1]["next_cursor"]
            )
        )
    assert sum(page["skipped_lines"] for page in pages) == 80
    assert sum(len(page["events"]) for page in pages) == 8


def test_a_pair_split_between_pages_keeps_its_outcome(tmp_path: Path) -> None:
    """An attempt's newer outcome remains context when it falls on the preceding page."""
    live = tmp_path / "events.jsonl"
    _emit(
        live,
        [
            _selfmod("same"),
            {
                "event_type": "block",
                "session_id": "same",
                "tool": "write_file",
                "tool_call_id": "same",
            },
        ],
    )
    first = _page(live, query=ActivityQuery(limit=1))
    second = _page(live, query=ActivityQuery(limit=1), cursor=first["next_cursor"])
    assert second["events"][0]["outcome"]["code"] == "attempt_blocked"
    assert first["summary"]["blocked"] == 1


@pytest.mark.parametrize("rotated", [False, True])
def test_an_answer_on_a_newer_page_belongs_to_its_question(tmp_path: Path, rotated: bool) -> None:
    """The question is on the older page, or in the older file, and still has its answer."""
    live = tmp_path / "events.jsonl"
    question = {
        "event_type": "unread_text",
        "session_id": "s1",
        "tool": "terminal",
        "tool_call_id": "c1",
        "rule_id": "petasos.selfmod.unread",
        "reason": "command that runs text the guard cannot read",
    }
    answer = {
        "event_type": "guardrail",
        "decision": "blocked",
        "kind": "unread",
        "session_id": "s1",
        "tool": "terminal",
        "tool_call_id": "c1",
    }
    _emit(live, [question])
    if rotated:
        live.rename(_rot(live))
    _emit(live, [answer])
    both = _page(live)["events"]
    first = _page(live, query=ActivityQuery(limit=1))
    second = _page(live, query=ActivityQuery(limit=1), cursor=first["next_cursor"])
    assert [row["event_type"] for row in second["events"]] == ["unread_text"]
    assert second["events"][0]["outcome"] == both[1]["outcome"]
    assert second["events"][0]["summary"] == both[1]["summary"]


def test_an_append_during_presentation_cannot_change_the_same_responses_figures(
    tmp_path: Path,
) -> None:
    """Presenting rows may take time; figures still use the records read with them."""
    live = tmp_path / "events.jsonl"
    _emit(live, [{"event_type": "quarantine", "reason": str(i)} for i in range(3)])
    appended = False

    def append_while_redacting(value: str, **_kwargs: object) -> str:
        nonlocal appended
        if not appended:
            appended = True
            _emit(live, [{"event_type": "bypassed_disarmed", "reason": "later"}])
        return value

    body = _page(live, redactor=append_while_redacting)
    assert appended
    assert len(body["events"]) == body["summary"]["total"] == body["options"]["total"] == 3
    assert body["summary"]["by_outcome"] == {"blocked": 3}
    assert _page(live)["summary"]["total"] == 4


def test_a_partial_line_completed_after_the_boundary_is_excluded(tmp_path: Path) -> None:
    """A newline appended later does not turn the old unfinished tail into an old event."""
    live = tmp_path / "events.jsonl"
    _emit(live, [{"event_type": "quarantine", "reason": str(i)} for i in range(4)])
    with live.open("a") as handle:
        handle.write('{"event_type":"quarantine","reason":"later"}')
    first = _page(live, query=ActivityQuery(limit=2))
    with live.open("a") as handle:
        handle.write("\n")
    second = _page(live, query=ActivityQuery(limit=2), cursor=first["next_cursor"])
    assert [event["reason"] for event in first["events"] + second["events"]] == [
        "3",
        "2",
        "1",
        "0",
    ]
    assert first["summary"]["total"] == 4
    assert _page(live)["summary"]["total"] == 5


def test_truncation_followed_by_regrowth_cannot_pass_for_the_original_record(
    tmp_path: Path,
) -> None:
    """A replacement generation can retain its inode and grow past the old cursor."""
    live = tmp_path / "events.jsonl"
    _emit(live, [{"event_type": "quarantine", "reason": f"old-{i}"} for i in range(4)])
    first = _page(live, query=ActivityQuery(limit=2))
    live.write_bytes(b"")
    _emit(live, [{"event_type": "quarantine", "reason": f"new-{i}"} for i in range(8)])
    with pytest.raises(ApiError) as refused:
        _page(live, query=ActivityQuery(limit=2), cursor=first["next_cursor"])
    assert refused.value.code == "record_changed"
    fresh = _page(live)
    assert fresh["summary"]["total"] == 8
    assert all(event["reason"].startswith("new-") for event in fresh["events"])


_UNREAD = {
    "event_type": "unread_text",
    "tool": "terminal",
    "session_id": "s",
    "severity": "high",
    "rule_id": "petasos.selfmod.unread",
}


def _decision(name: str, call: str | None = None, **more: Any) -> dict[str, Any]:
    ids = {} if call is None else {"tool_call_id": call}
    return {
        "event_type": "guardrail",
        "decision": name,
        "kind": "unread",
        "tool": "terminal",
        "session_id": "s",
        **ids,
        **more,
    }


@pytest.mark.parametrize(
    ("after", "code", "label", "sentence"),
    [
        (
            [_decision("held", "c", rule_id="petasos.guardrail.1.s")],
            "attempt_asked",
            "Asked a person",
            "Asked a person about a command Petasos could not read in full.",
        ),
        (
            [
                _decision("held", "c", rule_id="petasos.guardrail.1.s"),
                _decision("denied", rule_id="petasos.guardrail.1.s", scope="timeout"),
            ],
            "declined",
            "Not approved in time",
            "Nobody answered in time.",
        ),
        (
            [
                _decision("held", "c", rule_id="petasos.guardrail.1.s"),
                _decision("once", rule_id="petasos.guardrail.1.s", scope="session"),
            ],
            "approved",
            "Allowed once",
            "that covers this one call only.",
        ),
        ([_decision("refused", "c")], "attempt_blocked", "Blocked", "let the agent run one."),
        ([_decision("blocked", "c")], "attempt_blocked", "Blocked", "Another rule stopped it."),
        ([], "recorded", "Recorded", "Could not read a command in full."),
    ],
    ids=["asked", "timed-out", "for-the-session", "refused", "other-rule", "no-decision"],
)
def test_a_command_petasos_could_not_read_is_not_called_an_attempt(
    tmp_path: Path, after: list[dict[str, Any]], code: str, label: str, sentence: str
) -> None:
    """The record, and every decision on it, describe a question and not an attempt."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(live, [{**_UNREAD, "tool_call_id": "c"}, *after])
    page = _page(live)
    unread = next(event for event in page["events"] if event["event_type"] == "unread_text")
    assert unread["outcome"] == {"code": code, "label": label}
    assert unread["summary"].endswith(sentence)
    assert unread["kind_label"] == "Could not read a command"
    assert "adds no risk" in unread["outcome_note"]
    assert "could not read" in unread["rule_sentence"]
    for event in page["events"]:
        assert "attempt" not in event["summary"]
        assert "command Petasos could not read" in event["summary"] or event is unread
    summary = read_page(live, _rot(live), key=None, verification=_OFF, query=ActivityQuery())[
        "summary"
    ]
    assert summary["finding"] is None


def test_an_answer_for_the_session_says_which_later_changes_it_covers(tmp_path: Path) -> None:
    """A yes to a plugin change is not a yes to a settings change."""
    live = tmp_path / "petasos-enforcement.jsonl"
    answer = _decision(
        "session", kind="plugin", timestamp=1_700_000_000, until=1_700_001_800, scope="session"
    )
    _emit(live, [answer, {**answer, "kind": ""}])
    unnamed, plugin = (event["summary"] for event in _page(live)["events"])
    assert "allowed the agent to change the Petasos plugin" in plugin
    assert "later changes of this kind in this conversation, for 30 more minutes" in plugin
    # A record from before the kind was kept claims no more than it holds.
    assert "later changes" not in unnamed


@pytest.mark.parametrize("ids", [{"tool_call_id": "c"}, {}], ids=["call-id", "no-call-id"])
def test_an_answer_about_two_kinds_is_told_for_each(tmp_path: Path, ids: dict[str, str]) -> None:
    """One yes writes a record for each kind. The attempt takes the one it was asked about."""
    live = tmp_path / "petasos-enforcement.jsonl"
    rule = {"rule_id": "petasos.guardrail.1.s"}
    until = 1_700_000_000
    _emit(
        live,
        [
            {"event_type": "selfmod_attempt", "tool": "terminal", "session_id": "s", **ids},
            _decision("held", kind="restart", **rule, **ids),
            _decision("session", kind="restart", until=until, **rule),
            _decision("session", kind="package", until=until, **rule),
        ],
    )
    package, restart, _held, attempt = _page(live)["events"]
    assert "installed for Petasos" in package["summary"]
    assert "restart or update Hermes" in restart["summary"]
    assert attempt["summary"] == restart["summary"]
    # Each names its own kind, and neither says the answer covered nothing else.
    assert "no other" not in package["summary"] + restart["summary"]


def test_every_kind_of_change_is_told_apart(tmp_path: Path) -> None:
    """A person can see which kind they were asked about, for each kind an approval can have."""
    live = tmp_path / "petasos-enforcement.jsonl"
    kinds = list(_KIND_WORDS)
    _emit(live, [_decision("held", kind=kind) for kind in kinds])
    said = {
        kind: event["summary"]
        for kind, event in zip(reversed(kinds), _page(live)["events"], strict=True)
    }
    assert len(set(said.values())) == len(kinds)
    assert "restarting or updating Hermes" in said["restart"]
    assert "can switch Petasos off" in said["files"]


@pytest.mark.parametrize("reason", sorted(_QUESTIONS))
def test_an_unread_command_says_why_it_could_not_be_read(tmp_path: Path, reason: str) -> None:
    """Each reason the guard records has its own words, ahead of what the row does not mean."""
    live = tmp_path / "petasos-enforcement.jsonl"
    _emit(live, [{**_UNREAD, "tool_call_id": "c", "reason": reason}])
    note = _page(live)["events"][0]["outcome_note"]
    assert note.startswith("It ")
    assert note.endswith("it adds no risk.")
    key = "petasos.guardrail.1.s"
    _emit(live, [_decision("held", "c", target=reason, rule_id=key)])
    asked = _page(live)["events"][0]
    assert note.startswith(asked["outcome_note"])
    assert asked["target"] == asked["matched_note"] == ""


def test_a_conversation_stays_whole_after_hermes_shortens_it(tmp_path: Path) -> None:
    """An approval made after that carries a new transcript id beside its conversation."""
    live = tmp_path / "petasos-enforcement.jsonl"
    call = {"tool": "terminal", "tool_call_id": "c"}
    _emit(
        live,
        [
            {"event_type": "quarantine", "session_id": "talk", **call},
            {
                "event_type": "approval",
                "phase": "request",
                "session_id": "transcript-2",
                "conversation": "talk",
                **call,
            },
            {"event_type": "approval", "phase": "request", "session_id": "other", **call},
        ],
    )
    page = _page(live, query=ActivityQuery(session="talk"))
    assert [event["event_type"] for event in page["events"]] == ["approval", "quarantine"]
    assert {event["conversation"] for event in page["events"]} == {"talk"}
    # The transcript id still finds it.
    found = _page(live, query=ActivityQuery(text="transcript-2"))["events"]
    assert [event["conversation"] for event in found] == ["talk"]
