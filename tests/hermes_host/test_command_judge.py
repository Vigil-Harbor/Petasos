"""The ask predicate against Hermes's live command gate.

Skipped unless ``PETASOS_HERMES_SANDBOX`` names a prepared sandbox. Command
strings are passed to functions. Nothing is executed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.hermes_host.client import Sandbox, call, fresh_home
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "ask_harness.py"


@pytest.fixture(scope="module")
def result(petasos_wheel: Path) -> dict[str, Any]:
    home = fresh_home(petasos_wheel, "command-judge")
    return call(
        Sandbox(petasos_wheel, home),
        {"action": "ask"},
        harness=_HARNESS,
        timeout=180,
    )


@pytest.fixture(scope="module")
def rows(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = result["cases"]
    assert isinstance(found, list)
    return {str(row["name"]): row for row in found}


def test_where_the_gate_prompts_the_judge_is_a_person(rows: dict[str, dict[str, Any]]) -> None:
    for name in ("interactive", "docker_host"):
        row = rows[name]
        assert row["prompted"] is True, name
        assert row["approved"] is False, name
        assert row["judge"] == "person", name


def test_where_the_gate_approves_without_asking_the_judge_is_nobody(
    rows: dict[str, dict[str, Any]],
) -> None:
    for name in (
        "benign",
        "petasos_only",
        "headless",
        "mode_off",
        "yolo",
        "cron_approve",
        "single_query_approve",
        "unattended_approve",
        "docker",
        "docker_hardline",
    ):
        row = rows[name]
        assert row["approved"] is True, name
        assert row["prompted"] is False, name
        assert row["judge"] == "nobody", name


def test_smart_mode_has_a_guardian(rows: dict[str, dict[str, Any]]) -> None:
    """Both guardian outcomes have the same host owner before judgment."""
    approves = rows["smart_approves"]
    assert approves["approved"] is True
    assert approves["prompted"] is False
    assert approves["judge"] == "guardian_then_person"
    escalates = rows["smart_escalates"]
    assert escalates["prompted"] is True
    assert escalates["judge"] == "guardian_then_person"


def test_a_hardline_refusal_is_not_an_ask(rows: dict[str, dict[str, Any]]) -> None:
    row = rows["hardline"]
    assert row["approved"] is False
    assert row["prompted"] is False
    assert row["judge"] == "nobody"
    denied = rows["cron_deny"]
    assert denied["approved"] is False
    assert denied["prompted"] is False
    assert denied["judge"] == "nobody"


def test_a_missing_or_raising_detector_answers_no(rows: dict[str, dict[str, Any]]) -> None:
    for name in ("raises", "missing"):
        row = rows[name]
        assert row["prompted"] is True, name
        assert row["judge"] == "nobody", name


def test_the_thread_that_reads_commands_gets_the_same_answer(
    rows: dict[str, dict[str, Any]],
) -> None:
    """Hermes keeps the conversation and its approvals in the caller's context."""
    assert len(rows) > 15
    for name, row in rows.items():
        assert row["on_thread"] == row["judge"], name


def test_a_long_command_is_judged_in_time(result: dict[str, Any]) -> None:
    """Hermes still asks about one. Petasos does not wait to hear that it will.

    The times show it on real Hermes. What holds that the slow search is left out is
    ``test_the_slow_search_runs_only_after_an_earlier_yes`` in ``tests/hermes``.
    """
    row = next(row for row in result["cases"] if row["name"] == "long")
    assert row["prompted"] is True
    assert row["judge"] == "nobody"
    times = result["times"]
    print(times)
    # Twice the length takes about twice the time. It took nearly four times as long.
    assert times["whole"] < 3 * times["half"], times
    assert times["long"] < times["half"], times
