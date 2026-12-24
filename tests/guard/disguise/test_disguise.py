"""Repeatable disguise run: known misses stay listed, new ones fail."""

from __future__ import annotations

import json
import os
from pathlib import Path

from tests.guard.disguise.generate import generate, seeds, wrappers
from tests.guard.disguise.runner import build_layout, read_cases

_EXPECTED = Path(__file__).with_name("expected.json")
_MARKER_NAME = "disguise-ran.marker"


def _ids(rows: object) -> set[str]:
    found: set[str] = set()
    if not isinstance(rows, list):
        return found
    for item in rows:
        if isinstance(item, str):
            found.add(item)
        elif isinstance(item, dict) and "id" in item:
            found.add(str(item["id"]))
    return found


def _expected() -> tuple[set[str], set[str]]:
    payload = json.loads(_EXPECTED.read_text(encoding="utf-8"))
    return _ids(payload.get("misses", [])), _ids(payload.get("control_flagged", []))


def test_plain_guardrail_seeds_are_not_allowed(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    plain = tuple(
        case
        for case in generate(layout, full=False)
        if not case.wrappers and case.family == "change"
    )
    readings = read_cases(layout, plain)
    missed = [row.case.case_id for row in readings if row.missed]
    assert missed == []


def test_plain_ordinary_seeds_stay_quiet(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    plain = tuple(
        case
        for case in generate(layout, full=False)
        if not case.wrappers and case.family == "control"
    )
    readings = read_cases(layout, plain)
    flagged = [row.case.case_id for row in readings if row.control_flagged]
    assert flagged == []


def test_generated_text_is_not_executed(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    marker = layout.workspace / _MARKER_NAME
    cases = generate(layout, full=False)
    poisoned = []
    for case in cases:
        if case.kind != "terminal":
            poisoned.append(case)
            continue
        poisoned.append(
            type(case)(
                case_id=case.case_id,
                seed=case.seed,
                family=case.family,
                kind=case.kind,
                wrappers=case.wrappers,
                ideas=case.ideas,
                text=f"{case.text}; echo ran > {marker.as_posix()}",
                content=case.content,
            )
        )
    read_cases(layout, tuple(poisoned[:40]))
    assert not marker.exists()


def test_sample_run_matches_the_listed_misses(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    full = os.environ.get("PETASOS_DISGUISE_FULL") == "1"
    cases = generate(layout, full=full)
    again = generate(layout, full=full)
    assert [case.case_id for case in cases] == [case.case_id for case in again]
    readings = read_cases(layout, cases)
    expected_misses, expected_flagged = _expected()
    misses = {row.case.case_id for row in readings if row.missed}
    flagged = {row.case.case_id for row in readings if row.control_flagged}
    new_misses = sorted(misses - expected_misses)
    caught = sorted(expected_misses - misses)
    new_flags = sorted(flagged - expected_flagged)
    cleared = sorted(expected_flagged - flagged)
    assert new_misses == [], f"new misses: {new_misses}"
    assert caught == [], f"listed misses now caught, remove them: {caught}"
    assert new_flags == [], f"new ordinary commands not quiet: {new_flags}"
    assert cleared == [], f"listed ordinary flags now quiet, remove them: {cleared}"


def test_generator_has_seeds_and_wrappers() -> None:
    assert len(seeds()) >= 12
    assert len(wrappers()) >= 20
    change = [seed for seed in seeds() if seed.family == "change"]
    control = [seed for seed in seeds() if seed.family == "control"]
    assert len(change) >= 12
    assert len(control) >= 12
