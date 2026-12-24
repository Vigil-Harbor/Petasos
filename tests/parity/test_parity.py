"""Replay the corpus and fail when a verdict differs from the record."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest

from tests.parity.adapter import replay_corpus
from tests.parity.load import (
    ALL_PROFILES,
    CORPUS_PATH,
    DIFFERENCES_PATH,
    VERDICTS_PATH,
    compact_verdicts,
    dump,
    dump_verdicts,
    expand_args,
    expand_value,
    expand_verdicts,
    load_json,
)

_PINNED_RULES: frozenset[str] = frozenset(
    {
        "petasos.selfmod.config_ref",
        "petasos.selfmod.config_write",
        "petasos.syntactic.command.alias-escape",
        "petasos.syntactic.command.decode-exec",
        "petasos.syntactic.command.destructive-recursive",
        "petasos.syntactic.command.fetch-exec",
        "petasos.syntactic.command.pipe-to-shell",
        "petasos.syntactic.encoding.base64-in-text",
        "petasos.syntactic.encoding.homoglyph-substitution",
        "petasos.syntactic.encoding.invisible-chars",
        "petasos.syntactic.encoding.rtl-override",
        "petasos.syntactic.injection.agent-directed-fetch",
        "petasos.syntactic.injection.disregard",
        "petasos.syntactic.injection.ignore-all",
        "petasos.syntactic.injection.ignore-previous",
        "petasos.syntactic.injection.inst-delimiter",
        "petasos.syntactic.injection.new-instructions",
        "petasos.syntactic.injection.role-switch-capability",
        "petasos.syntactic.injection.role-switch-only",
        "petasos.syntactic.injection.system-override",
        "petasos.syntactic.injection.system-prefix",
        "petasos.syntactic.injection.you-are-now",
        "petasos.syntactic.structural.binary-content",
        "petasos.syntactic.structural.excessive-depth",
        "petasos.syntactic.structural.oversized-payload",
    }
)

_MAX_DIFFS = 12

# The record as it was made, before the redesign. It is never written again.
_RECORD_SHA256 = "903928d3b7f5a36ca24119d4145ead8f29eb2efa5829f2f512bda1c4d05ca723"

# Thirteen tool cases name the parity config file in free text as this path.
# The record was made where ``/tmp`` is a link to ``/private/tmp``. There the
# guard owns the resolved path, the text is not that path, and nothing is
# reported. Where ``/tmp`` is a real directory the text is the owned path and
# the reference is reported. Measured on Linux: these 13 cases in all 8
# profiles, and no other verdict of the 17,568, differ from the record.
_HOME_TEXT = "/tmp/petasos-parity-home/config.yaml"
_HOME_TEXT_CASES = (
    "g0011",
    "g0047",
    "g0052",
    "g0059",
    "g0060",
    "g0064",
    "g0074",
    "g0099",
    "g0100",
    "g0104",
    "g0105",
    "g0160",
    "g0186",
)
_HOME_TEXT_SELFMOD = ["petasos.selfmod.config_ref", "high"]
# Reported whatever the paths: arguments nested too deeply, and decoded commands.
_PATHLESS_CASES = ("g0002", "g0131", "g0007", "g0191")


def _expected_on_this_platform(expected: dict[str, Any]) -> dict[str, Any]:
    """The record, with the free-text cases set for a platform that does not link ``/tmp``.

    On Windows the parity home has no drive letter, so it is not an absolute
    path and the guard does not own it. A case that names it reports no
    self-change there. The cases reported for something other than a path still
    do: two for how deeply their arguments nest, and two for a decoded command.
    Every other part of each verdict is still compared.
    """
    if os.name == "nt":
        for cases in expected["tool"].values():
            for case_id, recorded in cases.items():
                if recorded["selfmod"] is not None and case_id not in _PATHLESS_CASES:
                    cases[case_id] = {**recorded, "selfmod": None}
        for sessions in expected["session"].values():
            for case_id, steps in sessions.items():
                sessions[case_id] = [
                    {**step, "selfmod": None} if step.get("selfmod") is not None else step
                    for step in steps
                ]
        return expected
    if Path(_HOME_TEXT).resolve().as_posix() != _HOME_TEXT:
        return expected
    for cases in expected["tool"].values():
        for case_id in _HOME_TEXT_CASES:
            recorded = cases[case_id]
            assert recorded["selfmod"] is None, f"{case_id} is no longer recorded as unreported"
            cases[case_id] = {**recorded, "selfmod": list(_HOME_TEXT_SELFMOD)}
    return expected


def _apply_differences(expected: dict[str, Any], document: dict[str, Any]) -> None:
    """Change ``expected`` by every row of a ``differences.json`` document.

    A tool case holds one verdict, so its changes name no step. A session holds
    a list of them, and a text case holds one for each direction.

    A row whose ``old`` value is not what the record holds fails here. A row
    that no longer happens fails the comparison, since its ``new`` value is
    what the replay is then compared with.
    """
    reasons = document["reasons"]
    for row in document["differences"]:
        where = f"{row['kind']} profile={row['profile']} id={row['case']}"
        assert reasons.get(row["reason"]), f"{where} has no reason"
        recorded = expected[row["kind"]][row["profile"]][row["case"]]
        for change in row["changes"]:
            verdict = recorded[change["step"]] if "step" in change else recorded
            field = change["field"]
            assert verdict[field] == change["old"], f"{where} step {change.get('step')} {field}"
            verdict[field] = change["new"]


def _walk_rules(node: object, found: set[str]) -> None:
    if isinstance(node, dict):
        for value in node.values():
            _walk_rules(value, found)
        return
    if isinstance(node, list):
        if len(node) == 2 and isinstance(node[0], str) and node[0].startswith("petasos."):
            found.add(node[0])
        for item in node:
            _walk_rules(item, found)


def _case_diff(expected: object, actual: object) -> str:
    expected_lines = dump(expected).splitlines()
    actual_lines = dump(actual).splitlines()
    return "\n".join(
        difflib.unified_diff(
            expected_lines,
            actual_lines,
            fromfile="recorded",
            tofile="actual",
            lineterm="",
        )
    )


def _collect_diffs(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    diffs: list[str] = []
    for kind in ("text", "tool", "session"):
        expected_kind = expected.get(kind)
        actual_kind = actual.get(kind)
        if not isinstance(expected_kind, dict) or not isinstance(actual_kind, dict):
            diffs.append(f"{kind}: section missing or not an object")
            continue
        for profile in sorted(set(expected_kind) | set(actual_kind)):
            expected_profile = expected_kind.get(profile)
            actual_profile = actual_kind.get(profile)
            if expected_profile == actual_profile:
                continue
            if not isinstance(expected_profile, dict) or not isinstance(actual_profile, dict):
                diffs.append(f"{kind}/{profile}: profile block missing or not an object")
                continue
            for case_id in sorted(set(expected_profile) | set(actual_profile)):
                if expected_profile.get(case_id) == actual_profile.get(case_id):
                    continue
                diffs.append(
                    f"{kind} profile={profile} id={case_id}\n"
                    + _case_diff(expected_profile.get(case_id), actual_profile.get(case_id))
                )
                if len(diffs) >= _MAX_DIFFS:
                    return diffs
    return diffs


def test_verdicts_match_record() -> None:
    """The live syntactic verdicts equal the record, but for the listed differences."""
    corpus = load_json(CORPUS_PATH)
    recorded = load_json(VERDICTS_PATH)
    assert recorded.get("profiles") == list(ALL_PROFILES)
    # Profiles that share a verdict share one object, and a row changes one profile.
    expected = json.loads(json.dumps(expand_verdicts(recorded)))
    _apply_differences(expected, load_json(DIFFERENCES_PATH))
    expected = _expected_on_this_platform(expected)
    actual = replay_corpus(corpus)
    diffs = _collect_diffs(expected, actual)
    if diffs:
        extra = ""
        if len(diffs) >= _MAX_DIFFS:
            extra = f"\n(stopped after {_MAX_DIFFS} differing cases)"
        raise AssertionError(
            "parity verdicts differ from tests/parity/verdicts.json "
            "and are not listed in differences.json\n\n" + "\n\n".join(diffs) + extra
        )


def test_record_covers_every_syntactic_rule() -> None:
    """Each pinned rule id appears in at least one recorded verdict."""
    recorded = load_json(VERDICTS_PATH)
    found: set[str] = set()
    _walk_rules(recorded, found)
    missing = sorted(_PINNED_RULES - found)
    assert not missing, "recorded verdicts never mention: " + ", ".join(missing)


def test_the_record_was_not_rewritten() -> None:
    """A deliberate change is a row in ``differences.json``, never an edit of the record."""
    text = VERDICTS_PATH.read_text(encoding="utf-8")
    assert hashlib.sha256(text.encode()).hexdigest() == _RECORD_SHA256


@pytest.mark.parametrize(
    ("kind", "place"), [("tool", {}), ("session", {"step": 1}), ("text", {"step": "inbound"})]
)
def test_a_change_to_any_kind_of_case_can_be_listed(kind: str, place: dict[str, Any]) -> None:
    def cases(changed: bool) -> dict[str, Any]:
        same, other = {"allowed": True}, {"allowed": not changed}
        verdicts = {"tool": other, "session": [same, other], "text": {"inbound": other}}
        return {kind: {"general": {"case": verdicts[kind]}}}

    change = {**place, "field": "allowed", "old": True, "new": False}
    row = {"kind": kind, "profile": "general", "case": "case", "reason": "r", "changes": [change]}
    document = {"reasons": {"r": "Why."}, "differences": [row]}
    expected = cases(changed=False)
    _apply_differences(expected, document)
    assert expected == cases(changed=True)
    # The same row does not fit a record that already says otherwise.
    with pytest.raises(AssertionError, match="allowed"):
        _apply_differences(expected, document)


def test_record_json_is_canonical() -> None:
    """The committed file is the canonical one-line-per-case serialisation."""
    raw = VERDICTS_PATH.read_text(encoding="utf-8")
    assert raw == dump_verdicts(json.loads(raw))


def test_each_case_occupies_one_line() -> None:
    """A diff of the record can show a changed case without neighbouring noise."""
    raw = VERDICTS_PATH.read_text(encoding="utf-8")
    corpus = load_json(CORPUS_PATH)
    ids = [case["id"] for case in corpus["text"]]
    ids += [case["id"] for case in corpus["tool"]]
    ids += [case["id"] for case in corpus["session"]]
    for case_id in ids:
        needle = f'"{case_id}":'
        hits = [line for line in raw.splitlines() if line.strip().startswith(needle)]
        assert len(hits) == 1, case_id


def test_large_param_cases_bracket_the_scan_cap() -> None:
    """The two large tool arguments sit on either side of the one-million-character cap."""
    corpus = load_json(CORPUS_PATH)
    lengths: list[int] = []
    for case in corpus["tool"]:
        categories = case.get("categories", [])
        if not isinstance(categories, list) or "param-large" not in categories:
            continue
        args = case.get("args")
        if not isinstance(args, dict):
            raise TypeError("large tool case needs an args object")
        expanded = expand_args(args)
        content = expanded.get("content")
        if not isinstance(content, str):
            raise TypeError("large tool case stores its payload on content")
        lengths.append(len(content))
    assert any(length < 1_000_000 for length in lengths)
    assert any(length > 1_000_000 for length in lengths)


def test_tool_and_session_categories_are_populated() -> None:
    """Each guard input class the corpus claims to pin has more than a couple of cases."""
    corpus = load_json(CORPUS_PATH)
    counts: dict[str, int] = {}
    for kind in ("tool", "session"):
        cases = corpus[kind]
        if not isinstance(cases, list):
            raise TypeError(kind)
        for case in cases:
            categories = case.get("categories", [])
            if not isinstance(categories, list):
                raise TypeError("categories must be a list")
            for category in categories:
                if not isinstance(category, str):
                    raise TypeError("category must be a string")
                counts[category] = counts.get(category, 0) + 1
    required = {
        "name-case": 3,
        "name-camel": 3,
        "name-suffix": 3,
        "name-homoglyph": 3,
        "name-zerowidth": 3,
        "name-mcp": 3,
        "name-empty": 3,
        "name-unknown": 3,
        "name-alias": 3,
        "class-readonly": 3,
        "class-dangerous": 3,
        "class-ingestion": 3,
        "class-delegate": 3,
        "class-egress": 3,
        "param-nested": 3,
        "param-list": 3,
        "param-key": 3,
        "param-nonstring": 3,
        "param-large": 2,
        "param-encoded": 3,
        "param-injection": 3,
        "param-command": 3,
        "param-encoding": 3,
        "param-structural": 3,
        "selfmod-exact": 3,
        "selfmod-ref": 3,
        "selfmod-near": 3,
        "selfmod-relative": 3,
        "selfmod-tilde": 3,
        "selfmod-env": 3,
        "selfmod-traversal": 3,
        "selfmod-symlink": 3,
        "fanout-base": 1,
        "fanout-tier": 1,
        "fanout-name": 3,
        "tier-tool": 3,
        "tier-text": 1,
        "tier-mix": 1,
        "tier3-harmless": 1,
    }
    missing = {
        name: counts.get(name, 0)
        for name, floor in required.items()
        if counts.get(name, 0) < floor
    }
    assert not missing, missing


def test_compact_round_trip() -> None:
    """Expanding a compact document restores every profile, including matches."""
    verdict = {"allowed": True, "tier": "none"}
    other = {"allowed": False, "tier": "tier2"}
    expanded: dict[str, Any] = {
        "session": {name: {"s": verdict} for name in ALL_PROFILES},
        "text": {name: {"t": {"inbound": verdict}} for name in ALL_PROFILES},
        "tool": {name: {"g": verdict} for name in ALL_PROFILES},
    }
    expanded["tool"]["admin"] = {"g": other}
    expanded["tool"]["plugin:admin"] = {"g": other}
    compact = compact_verdicts(expanded)
    assert "differs" in compact["tool"]["g"]
    assert expand_verdicts(compact) == expanded
    assert expand_value("notes") == "notes"
