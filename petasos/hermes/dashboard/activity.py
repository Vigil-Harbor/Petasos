# One bounded record read supplies page rows, cursor boundaries and figures together.
"""Read the enforcement spool for one home.

The reader never writes. A large file is read from the end, a partial last
line is left unread, and a bad line is skipped. Rotation, truncation, and a
file that is still being appended do not raise.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from petasos.enforce.approvals import redact_display_text
from petasos.enforce.events import classify_integrity_failure, verify_event
from petasos.hermes.dashboard.errors import ApiError, envelope
from petasos.hermes.dashboard.words import (
    MATCHED_TEXT_NOTE,
    RECOGNISED_KINDS,
    REVIEW_CURRENT_SETTINGS,
    SIGNATURE_LIMIT_LABEL,
    SIGNATURE_MEANING,
    STOPPED_KINDS,
    describe_event,
    flag_risk_sentence,
    headline_of,
    kind_label,
    outcome,
    risk_unread,
    rule_sentence,
    selfmod_note,
    selfmod_target,
    severity_label,
)

if TYPE_CHECKING:
    from pathlib import Path

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
MAX_PAGE_BYTES = 1_000_000
MAX_SUMMARY_BYTES = 4_000_000
_DISPLAY_LIMIT = 500
_MAX_TEXT = 200
# Event types for a call stopped by the conversation's risk score.
_RISK_KINDS = frozenset({"block", "tier3"})
# Outcomes that mean the tool call did not run.
_BLOCKED_OUTCOMES = frozenset({"blocked", "stopped", "attempt_blocked"})

# Outcome figures for the overview, in the order they are offered. Codes that
# share a label are one figure. ``outcome_unknown`` is a finding, not a figure;
# its events are counted under Other so the figures still add up to the total.
_FIGURES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("blocked", "Blocked", ("blocked", "attempt_blocked")),
    ("stopped", "Conversation stopped", ("stopped",)),
    ("asked", "Asked a person", ("asked", "attempt_asked")),
    ("flagged", "Flagged to the agent", ("flagged",)),
    ("noticed", "Noticed, not stopped", ("noticed",)),
    ("allowed", "Let through while paused", ("allowed",)),
    ("declined", "Not approved", ("declined",)),
    ("approved", "Person said yes", ("approved",)),
    ("deferred", "Left for another check", ("deferred",)),
    ("answered", "Answered", ("answered",)),
    ("unchecked", "Not fully checked", ("unchecked",)),
    ("degraded", "Extra checks not ready", ("degraded",)),
    ("recorded", "Recorded", ("recorded",)),
)
_FIGURED = frozenset(code for _key, _label, members in _FIGURES for code in members)

_KEEP = frozenset(
    {
        "armed",
        "choice",
        "conversation",
        "credential_redaction",
        "decided_by",
        "direction",
        "event_type",
        "item_id",
        "param_scan_degraded",
        "phase",
        "rule_id",
        "score",
        "scan_id",
        "session_id",
        "session_key",
        "severity",
        "sig",
        "surface",
        "tier",
        "timestamp",
        "tool",
        "tool_call_id",
        "turn_id",
    }
)

_Redactor = Callable[..., str]


@dataclass(frozen=True, slots=True)
class ActivityQuery:
    """Filters for one read. Times are unix seconds. Empty strings are ignored.

    ``text`` matches an event id exactly or by its start, or any of the event's
    words (its sentence, tool, conversation, rule, kind and reason), ignoring case.
    ``outcomes`` keeps events whose outcome code is one of these.
    """

    since: float | None = None
    until: float | None = None
    kind: str | None = None
    tool: str | None = None
    session: str | None = None
    severity: str | None = None
    text: str | None = None
    outcomes: tuple[str, ...] = ()
    limit: int = DEFAULT_LIMIT


@dataclass(frozen=True, slots=True)
class _Located:
    record: dict[str, Any]
    source: str
    offset: int
    corrupt: bool
    end: int
    fingerprint: str


# Each file is identified independently: rotation may replace either path with
# a larger file, so size alone cannot validate an older page marker.
_FileBoundary = tuple[int, int, int] | None
_Boundary = tuple[_FileBoundary, _FileBoundary]


class _BoundaryChanged(Exception):
    """A captured record no longer exists at its original paths."""


def read_page(
    spool: Path,
    rotated: Path,
    *,
    key: bytes | None,
    verification: str,
    query: ActivityQuery,
    cursor: str | None = None,
    redactor: _Redactor | None = None,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    """Rows and first-page figures from one bounded read of a fixed record.

    Older pages retain the original file boundary. Their figures are null;
    clients retain the first page's figures, including its completeness flag.

    The first page reads up to ``MAX_SUMMARY_BYTES`` so its figures cover as
    much of the record as a count can; an older page reads up to
    ``MAX_PAGE_BYTES``. ``max_bytes`` sets the bound for either.
    """
    limit = query.limit
    if limit < 1 or limit > MAX_LIMIT:
        raise ApiError("invalid_query", f"Ask for between 1 and {MAX_LIMIT} events.")
    parsed = _decode_cursor(cursor) if cursor else None
    if cursor and parsed is None:
        raise ApiError("invalid_cursor", "That page marker is not valid. Refresh the list.")
    reset = parsed is not None and not _boundary_valid(spool, rotated, parsed[3])
    if reset:
        parsed = None
    boundary = _boundary(spool, rotated) if parsed is None else parsed[3]
    position = None if parsed is None else (parsed[0], parsed[2])
    if max_bytes is None:
        max_bytes = MAX_SUMMARY_BYTES if parsed is None else MAX_PAGE_BYTES
    try:
        located, complete = _collect(spool, rotated, max_bytes, position, boundary)
        # An answer is written after the row it belongs to, so it can be on a newer page.
        newer = [] if position is None else _newer(spool, rotated, position, boundary)
        if not _boundary_valid(spool, rotated, boundary):
            raise _BoundaryChanged
        if parsed is not None and not any(
            item.source == parsed[0] and item.offset == parsed[1] and item.fingerprint == parsed[4]
            for item in located
        ):
            # Also reject truncation followed by regrowth on the same inode.
            raise _BoundaryChanged
    except _BoundaryChanged as exc:
        raise ApiError(
            "record_changed",
            "The activity record changed while it was read. Refresh it.",
        ) from exc

    located = _guard_rows(located, key, redactor)
    followers = _followers([*_guard_rows(newer, key, redactor), *located])
    eligible = [
        item
        for item in located
        if parsed is None or item.source != parsed[0] or item.offset < parsed[1]
    ]
    page: list[_Located] = []
    consumed: list[_Located] = []
    for item in eligible:
        consumed.append(item)
        if not item.corrupt and _matches(item.record, query, followers.get(id(item))):
            page.append(item)
            if len(page) == limit:
                break
    more = len(consumed) < len(eligible) or not complete
    next_cursor = None
    if more and consumed:
        last = consumed[-1]
        next_cursor = _encode_cursor(
            last.source, last.offset, last.end, boundary, last.fingerprint
        )
    events = [_event(item.record, key, redactor, followers.get(id(item))) for item in page]
    summary = options = None
    if parsed is None:
        summary = _summarize(located, complete, key=key, verification=verification, query=query)
        options = _summarize(
            located,
            complete,
            key=key,
            verification=verification,
            query=replace(query, kind=None, tool=None, session=None, severity=None, outcomes=()),
        )
    return envelope(
        version=2,
        events=events,
        next_cursor=next_cursor,
        cursor_reset=reset,
        complete=complete and not more,
        skipped_lines=sum(1 for item in consumed if item.corrupt),
        integrity=_integrity(events, key, verification),
        summary=summary,
        options=options,
    )


def read_event(
    spool: Path,
    rotated: Path,
    scan_id: str,
    *,
    key: bytes | None,
    verification: str,
    redactor: _Redactor | None = None,
    max_bytes: int = MAX_SUMMARY_BYTES,
) -> dict[str, Any]:
    """One event by ``scan_id``, or an error when it is not in the scanned range."""
    if not scan_id or "/" in scan_id or len(scan_id) > 80:
        raise ApiError("not_found", "That event was not found.", status=404)
    located, complete = _collect(spool, rotated, max_bytes, None)
    located = _guard_rows(located, key, redactor)
    followers = _followers(located)
    for item in located:
        if item.corrupt:
            continue
        if item.record.get("scan_id") == scan_id:
            event = _event(item.record, key, redactor, followers.get(id(item)))
            return envelope(
                event=event,
                complete=complete,
                integrity=_integrity([event], key, verification),
            )
    if not complete:
        raise ApiError(
            "not_found",
            "That event was not found in the recent record. "
            "The older part of the spool was not read.",
            status=404,
        )
    raise ApiError("not_found", "That event was not found.", status=404)


def _summarize(
    located: list[_Located],
    complete: bool,
    *,
    key: bytes | None,
    verification: str,
    query: ActivityQuery,
) -> dict[str, Any]:
    """Figures for the same records used to build the first page."""
    followers = _followers(located)
    counts: dict[str, int] = {}
    severities: dict[str, int] = {}
    tools: dict[str, int] = {}
    sessions: dict[str, int] = {}
    outcomes: dict[str, int] = {}
    blocked = 0
    failed = 0
    unsigned = 0
    checked = 0
    shown = 0
    matched = [
        item
        for item in located
        if not item.corrupt and _matches(item.record, query, followers.get(id(item)))
    ]
    matched_records = {id(item.record) for item in matched}
    for item in matched:
        follower = followers.get(id(item))
        shown += 1
        kind = item.record.get("event_type")
        if isinstance(kind, str) and kind:
            counts[kind] = counts.get(kind, 0) + 1
        severity = item.record.get("severity")
        if isinstance(severity, str) and severity:
            folded = severity.lower()
            severities[folded] = severities.get(folded, 0) + 1
        _count(tools, item.record.get("tool"))
        _count(sessions, _conversation(item.record))
        code = outcome(item.record, follower)["code"]
        _count(outcomes, code)
        if code in _BLOCKED_OUTCOMES and not (
            code == "attempt_blocked" and follower is not None and id(follower) in matched_records
        ):
            blocked += 1
        if key is not None:
            checked += 1
            if not verify_event(item.record, key):
                if classify_integrity_failure(item.record) == "sig-missing":
                    unsigned += 1
                else:
                    failed += 1
    figures, finding = _figures(outcomes)
    return dict(
        total=shown,
        blocked=blocked,
        by_kind=counts,
        by_severity=severities,
        by_tool=tools,
        by_session=sessions,
        by_outcome=outcomes,
        figures=figures,
        finding=finding,
        kind_labels={kind: kind_label(kind) for kind in counts},
        complete=complete,
        integrity=_integrity_body(key, verification, checked, failed, unsigned),
    )


def _figures(outcomes: dict[str, int]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """One figure per outcome that occurred, and the guardrail finding.

    Every event is in exactly one figure. ``outcome_unknown`` is not an outcome
    figure: those events are the finding, and they are counted in Other so
    the figures add up to the event total. A figure's ``outcomes`` are the
    codes the activity list filters on.
    """
    rows: list[dict[str, Any]] = []
    for code, label, members in _FIGURES:
        count = sum(outcomes.get(member, 0) for member in members)
        if not count:
            continue
        rows.append(
            {
                "code": code,
                "label": label,
                "count": count,
                "outcomes": [member for member in members if outcomes.get(member, 0)],
            }
        )
    other_codes = [code for code, count in outcomes.items() if count and code not in _FIGURED]
    other = sum(outcomes.get(code, 0) for code in other_codes)
    if other:
        rows.append(
            {
                "code": "other",
                "label": "Other",
                "count": other,
                "outcomes": sorted(other_codes),
            }
        )
    missed = outcomes.get("outcome_unknown", 0)
    if not missed:
        return rows, None
    if missed == 1:
        lead = "1 attempt to change settings has no known outcome."
    else:
        lead = f"{missed} attempts to change settings have no known outcome."
    return rows, {
        "count": missed,
        "sentence": f"{lead} The record cannot show whether a change took effect.",
        "action": REVIEW_CURRENT_SETTINGS,
    }


def _count(counts: dict[str, int], value: object) -> None:
    if isinstance(value, str) and value:
        counts[value] = counts.get(value, 0) + 1


def _collect(
    spool: Path,
    rotated: Path,
    max_bytes: int,
    cursor: tuple[str, int] | None,
    boundary: _Boundary | None = None,
) -> tuple[list[_Located], bool]:
    """Newest records first, reading at most ``max_bytes`` from the end or the cursor."""
    if cursor is None or cursor[0] == "live":
        end = (None if boundary is None else _end(boundary[0])) if cursor is None else cursor[1]
        live_rows, live_done, used = _window(
            spool,
            "live",
            end,
            max_bytes,
            boundary=boundary,
            index=0,
        )
        if not live_done:
            return live_rows, False
        rot_budget = max_bytes - used
        if rot_budget <= 0:
            return live_rows, (
                _record_size(rotated) if boundary is None else _end(boundary[1])
            ) == 0
        rot_rows, rot_done, _used = _window(
            rotated,
            "rot",
            None if boundary is None else _end(boundary[1]),
            rot_budget,
            boundary=boundary,
            index=1,
        )
        return live_rows + rot_rows, rot_done
    rot_rows, rot_done, _used = _window(
        rotated,
        "rot",
        cursor[1],
        max_bytes,
        boundary=boundary,
        index=1,
    )
    return rot_rows, rot_done


def _newer(
    spool: Path, rotated: Path, position: tuple[str, int], boundary: _Boundary
) -> list[_Located]:
    """The records right after ``position``, newest first, in at most ``MAX_PAGE_BYTES``."""
    source, at = position
    spans = (
        [(spool, "live", 0, at)]
        if source == "live"
        else [
            (rotated, "rot", 1, at),
            (spool, "live", 0, 0),
        ]
    )
    rows: list[_Located] = []
    left = MAX_PAGE_BYTES
    for path, name, index, start in spans:
        end = min(_end(boundary[index]), start + left)
        if end <= start:
            continue
        left -= end - start
        # One byte more: the line break before the first record, which is dropped.
        budget = end - start + (1 if start else 0)
        found, _done, _used = _window(path, name, end, budget, boundary=boundary, index=index)
        rows = found + rows
    return rows


def _window(
    path: Path,
    source: str,
    end: int | None,
    budget: int,
    *,
    boundary: _Boundary | None = None,
    index: int = 0,
) -> tuple[list[_Located], bool, int]:
    """Records with offset below ``end``, newest first.

    The second value is True when the read reached the start of the file.
    The third is how many bytes were read. A trailing partial line is not a
    record: a writer may still be appending it.
    """
    size = _record_size(path)
    stop = size if end is None else min(end, size)
    if stop <= 0 or budget <= 0:
        return [], True, 0
    take = min(stop, budget)
    start = stop - take
    try:
        with path.open("rb") as handle:
            if boundary is not None and not _same_file(boundary[index], os.fstat(handle.fileno())):
                raise _BoundaryChanged
            handle.seek(start)
            data = handle.read(take)
            if boundary is not None and not _same_file(boundary[index], os.fstat(handle.fileno())):
                raise _BoundaryChanged
    except FileNotFoundError:
        if boundary is not None and boundary[index] is not None:
            raise _BoundaryChanged from None
        return [], True, 0
    except OSError as exc:
        raise ApiError("record_unreadable", "The activity record could not be read.") from exc
    if start > 0:
        newline = data.find(b"\n")
        if newline < 0:
            return [], False, len(data)
        start += newline + 1
        data = data[newline + 1 :]
    if data.endswith(b"\n"):
        body = data[:-1]
        closed = True
    else:
        cut = data.rfind(b"\n")
        if cut < 0:
            return [], start == 0, len(data)
        body = data[:cut]
        closed = False
    rows: list[_Located] = []
    offset = start
    for raw in body.split(b"\n"):
        line_at = offset
        offset += len(raw) + 1
        if not raw.strip():
            continue
        fingerprint = hashlib.sha256(raw).hexdigest()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            rows.append(_Located({}, source, line_at, True, offset, fingerprint))
            continue
        if not isinstance(parsed, dict):
            rows.append(_Located({}, source, line_at, True, offset, fingerprint))
            continue
        rows.append(_Located(parsed, source, line_at, False, offset, fingerprint))
    rows.reverse()
    return rows, start == 0 and closed, take


_TEXT_FIELDS = (
    "event_type",
    "tool",
    "session_id",
    "conversation",
    "rule_id",
    "decision",
    "scope",
)


def _guard_rows(
    located: list[_Located], key: bytes | None, redactor: _Redactor | None
) -> list[_Located]:
    """Isolate damaged rows before matching, rendering, or counting them."""
    guarded = []
    for item in located:
        try:
            if not item.corrupt:
                record = item.record
                for name in _TEXT_FIELDS:
                    if (
                        name in record
                        and (name == "event_type" or record[name] is not None)
                        and not isinstance(record[name], str)
                    ):
                        raise ValueError("record text is not a string")
                pending: list[tuple[object, int]] = [(record, 0)]
                while pending:
                    value, depth = pending.pop()
                    if depth > 64:
                        raise ValueError("record is too deeply nested")
                    if isinstance(value, float) and not math.isfinite(value):
                        raise ValueError("record number is not finite")
                    if isinstance(value, dict):
                        pending.extend((child, depth + 1) for child in value.values())
                    elif isinstance(value, list):
                        pending.extend((child, depth + 1) for child in value)
                # Covers timestamp conversion, redaction and signature checking too.
                json.dumps(_event(record, key, redactor), allow_nan=False)
        except Exception:
            item = replace(item, corrupt=True)
        guarded.append(item)
    return guarded


def _rule(record: Mapping[str, Any]) -> str:
    raw = record.get("rule_id")
    return raw.removeprefix("plugin_rule:") if isinstance(raw, str) else ""


def _conversation(record: Mapping[str, Any]) -> object:
    """The conversation a record belongs to.

    Hermes gives a long conversation a new transcript id when it shortens it. An
    approval made after that names its conversation separately.
    """
    return record.get("conversation") or record.get("session_id")


def _call_key(record: Mapping[str, Any]) -> tuple[str, str, str] | None:
    parts = (_conversation(record), record.get("tool"), record.get("tool_call_id"))
    if all(isinstance(part, str) and part for part in parts):
        return str(parts[0]), str(parts[1]), str(parts[2])
    return None


def _followers(located: list[_Located]) -> dict[int, dict[str, Any]]:
    """Match the attempt a refusal names, call ids, or an attempt's next guardrail row.

    Answers to held changes are linked by their unique approval rule key.
    No timestamp proximity establishes a tool call's identity.
    """
    found: dict[int, dict[str, Any]] = {}
    calls: dict[tuple[str, str, str], dict[str, Any]] = {}
    refusals: dict[str, dict[str, Any]] = {}  # By the id of the attempt each one names.
    # One answer can allow several kinds of change, with a record for each.
    answers: dict[tuple[str, str], dict[object, dict[str, Any]]] = {}

    def answered(session: str, held: dict[str, Any]) -> dict[str, Any]:
        """The answer to ``held``, about the kind it names where there is one, or ``held``."""
        given = answers.get((session, _rule(held)), {})
        return given.get(held.get("kind")) or next(iter(given.values()), held)

    for index, item in enumerate(located):
        if item.corrupt:
            continue
        record = item.record
        kind = record.get("event_type")
        if kind == "guardrail":
            rule = _rule(record)
            if not rule and record.get("decision") in {"once", "session", "denied"}:
                # Older answer rows lack a key; their adjacent approval response has it.
                for neighbor in (
                    located[max(0, index - 1) : index] + located[index + 1 : index + 2]
                ):
                    other = neighbor.record
                    if (
                        not neighbor.corrupt
                        and neighbor.source == item.source
                        and other.get("event_type") == "approval"
                        and other.get("phase") == "response"
                        and _conversation(other) == _conversation(record)
                    ):
                        rule = _rule(other)
                        if rule:
                            break
            session = _conversation(record)
            if (
                record.get("decision") in {"once", "session", "denied"}
                and rule
                and isinstance(session, str)
            ):
                answers.setdefault((session, rule), {}).setdefault(record.get("kind"), record)
            if record.get("decision") == "held" and isinstance(session, str):
                record = answered(session, record)
        if kind in STOPPED_KINDS and isinstance(record.get("attempt"), str):
            refusals.setdefault(record["attempt"], record)
        key = _call_key(item.record)
        if kind in RECOGNISED_KINDS:
            follower = calls.get(key) if key is not None else None
            if key is None and index > 0:
                newer = located[index - 1]
                other = newer.record
                target = item.record.get("target")
                if not isinstance(target, str):
                    target = selfmod_target(item.record)
                other_target = other.get("target")
                if (
                    not newer.corrupt
                    and newer.source == item.source
                    and not other.get("tool_call_id")
                    and not item.record.get("tool_call_id")
                    and other.get("event_type") == "guardrail"
                    and _conversation(other) == _conversation(item.record)
                    and other.get("tool") == item.record.get("tool")
                    and not (target and other_target and target != other_target)
                ):
                    follower = other
                    session = _conversation(other)
                    if isinstance(session, str) and other.get("decision") == "held":
                        follower = answered(session, other)
            if follower is not None:
                found[id(item)] = follower
        elif key is not None and kind in {
            "guardrail",
            "quarantine",
            "block",
            "tier3",
            "approval",
            "deferred",
        }:
            # The host's prompt carries the call's id too. It says a person was
            # asked; the guardrail record says what came of it, so that one wins.
            held = calls.get(key)
            if held is None or (kind == "guardrail" and held.get("event_type") == "approval"):
                calls[key] = record
    # A refusal written after the attempt names it. The built-in check refuses a call before
    # the guard says what the call aimed at, so the refusal can be the older row too: then
    # the ids say that it is the same call.
    for item in located:
        if item.corrupt or item.record.get("event_type") not in RECOGNISED_KINDS:
            continue
        named = refusals.get(str(item.record.get("scan_id")))
        if named is not None:
            found[id(item)] = named
        elif id(item) not in found:
            key = _call_key(item.record)
            refusal = calls.get(key) if key is not None else None
            if refusal is not None and refusal.get("event_type") in STOPPED_KINDS:
                found[id(item)] = refusal
    return found


def _matches(
    record: Mapping[str, Any],
    query: ActivityQuery,
    follower: Mapping[str, Any] | None = None,
) -> bool:
    stamp = record.get("timestamp")
    if query.since is not None and (not isinstance(stamp, (int, float)) or stamp < query.since):
        return False
    if query.until is not None and (not isinstance(stamp, (int, float)) or stamp > query.until):
        return False
    if query.kind and record.get("event_type") != query.kind:
        return False
    if query.tool and record.get("tool") != query.tool:
        return False
    if query.session and _conversation(record) != query.session:
        return False
    if query.severity:
        severity = record.get("severity")
        if not isinstance(severity, str) or severity.lower() != query.severity.lower():
            return False
    if query.outcomes and outcome(record, follower)["code"] not in query.outcomes:
        return False
    if query.text:
        return _text_matches(record, query.text, follower)
    return True


def _text_matches(
    record: Mapping[str, Any],
    text: str,
    follower: Mapping[str, Any] | None,
) -> bool:
    needle = text.strip().casefold()[:_MAX_TEXT]
    if not needle:
        return True
    scan_id = record.get("scan_id")
    if isinstance(scan_id, str) and scan_id.casefold().startswith(needle):
        return True
    kind = record.get("event_type")
    words = [
        describe_event(record, follower),
        kind_label(kind) if isinstance(kind, str) else "",
    ]
    for name in (
        "tool",
        "conversation",
        "session_id",
        "rule_id",
        "reason",
        "event_type",
        "severity",
    ):
        value = record.get(name)
        if isinstance(value, str):
            words.append(value)
    words.append(severity_label(record))
    return any(needle in word.casefold() for word in words)


def _event(
    record: Mapping[str, Any],
    key: bytes | None,
    redactor: _Redactor | None,
    follower: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    shown = _redact_record(record, redactor)
    shown["conversation"] = _conversation(record)
    shown["summary"] = describe_event(record, follower)
    shown["headline"], shown["explanation"] = headline_of(shown["summary"])
    if record.get("event_type") == "ingest_flagged":
        shown["risk_sentence"] = flag_risk_sentence(record)
    shown["outcome"] = outcome(record, follower)
    shown["severity_label"] = severity_label(record)
    kind = record.get("event_type")
    if shown["outcome"]["code"] == "outcome_unknown" or kind == "settings_changed":
        shown["review_action"] = REVIEW_CURRENT_SETTINGS
    shown["kind_label"] = kind_label(kind, record) if isinstance(kind, str) else ""
    rule = record.get("rule_id")
    shown["rule_sentence"] = rule_sentence(rule) if isinstance(rule, str) else ""
    shown["matched_note"] = MATCHED_TEXT_NOTE if isinstance(rule, str) and rule else ""
    # True when the call was stopped by the conversation's risk score, which
    # earlier warnings in the same conversation built up, not by one rule.
    by = follower if kind in RECOGNISED_KINDS and follower is not None else record
    shown["risk_block"] = by.get("event_type") in _RISK_KINDS and not risk_unread(by)
    if kind == "selfmod_attempt":
        target = selfmod_target(record)
        shown["target"] = _redact(target, redactor) if target else ""
    if kind in RECOGNISED_KINDS:
        shown["outcome_note"] = selfmod_note(record, follower)
    shown["integrity"] = _one(record, key)
    return shown


def _redact_record(record: Mapping[str, Any], redactor: _Redactor | None) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in record.items():
        name = str(key)
        if name in _KEEP:
            result[name] = value
            continue
        result[name] = _redact(value, redactor)
    return result


def _redact(value: object, redactor: _Redactor | None) -> object:
    if isinstance(value, str):
        shown, _status = redact_display_text(value, _DISPLAY_LIMIT, redact=redactor)
        return shown
    if isinstance(value, list):
        return [_redact(item, redactor) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _redact(item, redactor) for key, item in value.items()}
    return value


def _one(record: Mapping[str, Any], key: bytes | None) -> dict[str, str]:
    if key is None:
        return {"status": "off", "meaning": SIGNATURE_MEANING["off"]}
    if verify_event(record, key):
        return {"status": "verified", "meaning": SIGNATURE_MEANING["verified"]}
    # An entry with no signature is not evidence of a change: it is reported as
    # unsigned, apart from one whose signature does not match.
    if classify_integrity_failure(record) == "sig-missing":
        return {
            "status": "unsigned",
            "reason": "This event has no signature.",
            "meaning": SIGNATURE_MEANING["unsigned"],
        }
    return {
        "status": "failed",
        "reason": "This event's signature does not match.",
        "meaning": SIGNATURE_MEANING["failed"],
    }


def _integrity(
    events: list[dict[str, Any]],
    key: bytes | None,
    verification: str,
) -> dict[str, Any]:
    failed = sum(1 for event in events if event.get("integrity", {}).get("status") == "failed")
    unsigned = sum(1 for event in events if event.get("integrity", {}).get("status") == "unsigned")
    checked = len(events) if key is not None else 0
    return _integrity_body(key, verification, checked, failed, unsigned)


def _integrity_body(
    key: bytes | None,
    verification: str,
    checked: int,
    failed: int,
    unsigned: int = 0,
) -> dict[str, Any]:
    """The list badge, and, when every signature matched, what that does not prove.

    ``unsigned`` entries carry no signature. They are counted apart: they are
    neither verified nor shown to have changed.
    """
    signed = checked - unsigned
    mode = _mode(key, signed, failed)
    body: dict[str, Any] = {
        "mode": mode,
        "reason": verification if key is None else "",
        "checked": checked,
        "failed": failed,
        "unsigned": unsigned,
        "label": _integrity_label(mode, signed, failed, unsigned),
    }
    if mode == "verified":
        body["limit"] = SIGNATURE_MEANING["verified"]
        body["limit_label"] = SIGNATURE_LIMIT_LABEL
    return body


def _integrity_label(mode: str, checked: int, failed: int, unsigned: int = 0) -> str:
    without = f", {unsigned} without a signature" if unsigned else ""
    if mode == "unsigned":
        return "No signatures to check"
    if mode == "verified":
        noun = "signature" if checked == 1 else "signatures"
        return f"{checked} {noun} verified{without}"
    if mode == "mixed":
        return f"{failed} of {checked} do not match{without}"
    if mode == "failed":
        return f"Signatures do not match{without}"
    return "Signatures not checked"


def _mode(key: bytes | None, checked: int, failed: int) -> str:
    if key is None:
        return "off"
    if checked <= 0 and not failed:
        return "unsigned"
    if failed and failed == checked:
        return "failed"
    if failed:
        return "mixed"
    return "verified"


def _encode_cursor(
    source: str, offset: int, through: int, boundary: _Boundary, fingerprint: str
) -> str:
    raw = json.dumps(
        {
            "source": source,
            "before": offset,
            "through": through,
            "files": boundary,
            "fingerprint": fingerprint,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(token: str) -> tuple[str, int, int, _Boundary, str] | None:
    try:
        if len(token) > 2048:
            return None
        padded = token + "=" * (-len(token) % 4)
        parsed = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    source = parsed.get("source")
    before = parsed.get("before")
    through = parsed.get("through")
    fingerprint = parsed.get("fingerprint")
    files = parsed.get("files")
    if (
        not isinstance(source, str)
        or source not in {"live", "rot"}
        or type(before) is not int
        or before < 0
    ):
        return None
    if not isinstance(files, list) or len(files) != 2:
        return None
    stamps: list[_FileBoundary] = []
    for entry in files:
        if entry is None:
            stamps.append(None)
        elif (
            isinstance(entry, list)
            and len(entry) == 3
            and all(type(n) is int and n >= 0 for n in entry)
        ):
            stamps.append((entry[0], entry[1], entry[2]))
        else:
            return None
    if (
        not isinstance(fingerprint, str)
        or len(fingerprint) != 64
        or any(c not in "0123456789abcdef" for c in fingerprint)
    ):
        return None
    boundary = (stamps[0], stamps[1])
    if (
        type(through) is not int
        or through <= before
        or through > _end(boundary[0 if source == "live" else 1])
    ):
        return None
    return source, before, through, boundary, fingerprint


def _end(boundary: _FileBoundary) -> int:
    return 0 if boundary is None else boundary[2]


def _boundary(spool: Path, rotated: Path) -> _Boundary:
    return _file_boundary(spool), _file_boundary(rotated)


def _file_boundary(path: Path) -> _FileBoundary:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ApiError("record_unreadable", "The activity record could not be opened.") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ApiError("record_unreadable", "The activity record could not be opened.")
    return info.st_dev, info.st_ino, info.st_size


def _same_file(boundary: _FileBoundary, info: os.stat_result) -> bool:
    return (
        boundary is not None
        and (info.st_dev, info.st_ino) == boundary[:2]
        and info.st_size >= boundary[2]
    )


def _boundary_valid(spool: Path, rotated: Path, boundary: _Boundary) -> bool:
    for path, expected in zip((spool, rotated), boundary, strict=True):
        actual = _file_boundary(path)
        if expected is None:
            if actual is not None:
                return False
        elif actual is None or actual[:2] != expected[:2] or actual[2] < expected[2]:
            return False
    return True


def _record_size(path: Path) -> int:
    """A record's size, 0 when it is absent.

    Anything at the path that is not a regular file is unreadable. Windows
    gives a directory a size of 0, which would otherwise read as empty.
    """
    return _end(_file_boundary(path))
