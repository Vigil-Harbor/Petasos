"""The Petasos tab loads in a real Hermes dashboard and every view renders.

Skipped unless ``PETASOS_HERMES_SANDBOX`` names a prepared sandbox. The
browser is the sandbox's own (``<sandbox>/shot``; see ``capture_round.py``).
Without it the test is skipped with that reason.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from tests.hermes_host.capture_round import run_browser
from tests.hermes_host.client import invoke, sandbox_env
from tests.hermes_host.dashboard_server import start, stop
from tests.hermes_host.demo_home import DEMO_HARNESS, choose, prepare, prepare_trial
from tests.hermes_host.marks import requires_hermes_sandbox

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = requires_hermes_sandbox

_LABELS = {
    "overview": "Overview",
    "activity": "Activity",
    "tryit": "Try it",
    "settings": "Settings",
}


@pytest.fixture(scope="module")
def tab_report(petasos_wheel: Path) -> Iterator[dict[str, Any]]:
    """One demonstration home, one dashboard, one browser pass over every view."""
    sandbox = petasos_wheel
    if not (sandbox / "shot" / "bin" / "python").is_file():
        pytest.skip(f"no browser environment at {sandbox / 'shot'}; see capture_round.py")
    dist = sandbox / "src" / "hermes-agent" / "hermes_cli" / "web_dist" / "index.html"
    if not dist.is_file():
        pytest.fail(f"dashboard bundle is missing: {dist}")
    home = Path(prepare(sandbox, "tab")["home"])
    board = start(sandbox, home)
    try:
        yield run_browser(sandbox, {"action": "check", "url": board.url}, timeout=300)
    finally:
        assert stop(board.pid), f"dashboard {board.pid} is still running"
    assert not (home / "logs" / "gateway.log").exists(), "the dashboard started a gateway"


def test_no_script_error_and_no_failed_api_call(tab_report: dict[str, Any]) -> None:
    """The tab's script runs cleanly and every Petasos API call it makes succeeds."""
    assert tab_report["errors"] == []
    assert tab_report["failed"] == []


@pytest.mark.parametrize("view", sorted(_LABELS))
def test_each_view_renders_content(tab_report: dict[str, Any], view: str) -> None:
    """Each view is selected, finished loading, and shows real content."""
    seen = tab_report["views"][view]
    assert seen["selected"].lower().startswith(_LABELS[view].lower()), seen
    assert seen["loading"] is False, seen
    assert seen["chars"] > 200, seen


@pytest.mark.parametrize("view", sorted(_LABELS))
def test_each_view_takes_and_gives_focus_well(tab_report: dict[str, Any], view: str) -> None:
    """Tab reaches the view's controls, shows a ring on each, and moves on past them.

    A view that grabs focus when it opens, a control that takes focus without a
    visible ring, or a trap that keeps Tab inside the tab fails here. Try it is
    the one view that starts in a control: its box, so a person can type at once.
    """
    focus = tab_report["focus"][view]
    assert focus["stolen"] is (view == "tryit"), focus
    assert focus["entered"] is True, focus
    assert focus["distinct"] >= 4, focus
    assert focus["invisible"] == [], focus
    assert focus["left"] is True, focus


def test_a_paused_tab_shows_no_check_running(tab_report: dict[str, Any]) -> None:
    """While protection is paused, no check anywhere in the tab is drawn as running.

    The Overview's Checks panel and Try it's list of checks both draw a
    check's state from the API's operating value. Paused through the tab's
    own button, neither may show a check running, and no sentence may say
    the checks always run.
    """
    paused = tab_report["paused"]
    assert paused["overview"], paused
    assert "running" not in paused["overview"], paused
    assert "paused" in paused["overview"], paused
    assert paused["tryit"], paused
    assert "checked" not in paused["tryit"], paused
    assert "paused" in paused["tryit"], paused
    assert "always run" not in paused["overview_text"].lower()
    assert "These apply when protection resumes." in paused["overview_text"]
    assert "including changes to Petasos's own settings" in paused["overview_text"]
    # A pause lets every call through, so nothing promises an approval first.
    assert (
        "Petasos does not stop the agent from changing these settings" in paused["overview_text"]
    )
    assert "Every rule is on" not in paused["overview_text"]


def test_the_tab_says_what_the_record_can_show(tab_report: dict[str, Any]) -> None:
    """Overview, Activity and the search fields use the words the API serves."""
    overview = tab_report["views"]["overview"]["text"]
    activity = tab_report["views"]["activity"]["text"]
    folded = overview.casefold()
    assert "uses every built-in rule" in folded
    assert "open. the agent" not in folded
    assert "fresh approval" in folded
    assert "pinned" not in folded
    assert "pinning" not in folded
    assert "attempt to change settings was not stopped" not in folded
    assert "attempt to change settings were not stopped" not in folded
    assert "show changed settings" not in folded
    assert "setting changes not stopped" not in folded
    assert "Nobody could be asked" in activity
    assert "did not let the agent change its own guardrails" in activity
    assert "Changed " in activity
    assert "The record does not say who made this change" in activity
    assert "signatures verified" in activity
    assert "Signed ·" not in activity
    assert "No rule" in activity
    assert tab_report["activity_search"] == {
        "label": "Search activity",
        "placeholder": "Search activity",
    }
    assert tab_report["settings_search"] == {
        "label": "Search settings",
        "placeholder": "Search settings",
    }
    tryit = tab_report["views"]["tryit"]["text"]
    assert "adds no Activity record" in tryit


@pytest.fixture(scope="module")
def current_dashboard(petasos_wheel: Path) -> Iterator[str]:
    """A separate home for saves and injected read failures, with a usable test key."""
    home = Path(prepare(petasos_wheel, "current-reading", populate=False)["home"])
    (home / ".env").write_text("PETASOS_SESSION_SECRET=Y3VycmVudC1yZWFkaW5n\n")
    board = start(petasos_wheel, home)
    try:
        yield board.url
    finally:
        assert stop(board.pid)


def _profile_check(name: str, status: str, summary: str, step: str) -> dict[str, Any]:
    return {
        "id": name,
        "status": status,
        "summary": summary,
        "meaning": "",
        "next_step": step,
        "detail": [],
    }


def test_overview_names_another_profile_that_is_not_checked(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """A note about another profile is shown, and only a warning changes the headline."""
    linked = _profile_check("profile_work", "info", "Work is a link.", "petasos doctor --home w")
    old = _profile_check("profile_old", "warn", "Old has the plugin from 0.5.", "petasos up old")
    report = run_browser(
        petasos_wheel,
        {
            "action": "current",
            "url": current_dashboard,
            "case": "profiles",
            "linked": linked,
            "old": old,
            "other_warning": _profile_check("elsewhere", "warn", "Something else.", ""),
        },
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["none"]["notes"] == [], report
    assert report["linked"] == {
        **report["none"],
        "notes": [linked["summary"]],
        "commands": [linked["next_step"]],
    }, report
    # The warning is the headline, and is not said twice.
    assert report["old"]["title"] == old["summary"], report
    assert report["old"]["notes"] == [linked["summary"]], report
    assert report["old"]["commands"] == [old["next_step"], linked["next_step"]], report
    # Behind another warning it is still said.
    assert report["behind"]["title"] == "Something else.", report
    assert report["behind"]["notes"] == [old["summary"]], report


def test_overview_repeats_what_doctor_says_of_real_profiles(petasos_wheel: Path) -> None:
    """A linked profile, one without Petasos and one still on 0.5, each on disk."""
    home = Path(prepare(petasos_wheel, "real-profiles", populate=False)["home"])
    profiles = home / "profiles"
    away = home.with_name(home.name + "-away")
    on = "plugins:\n  enabled:\n    - petasos\n"
    for folder, config in (
        (away, on),
        (profiles / "writer", "plugins:\n  enabled: []\n"),
        (profiles / "coder", on),
    ):
        folder.mkdir(parents=True)
        (folder / "config.yaml").write_text(config, encoding="utf-8")
    (profiles / "work").symlink_to(away, target_is_directory=True)
    old = profiles / "coder" / "plugins" / "petasos"
    old.mkdir(parents=True)
    (old / "__init__.py").write_text("from petasos._types import Any\n", encoding="utf-8")
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "other_profiles", "url": board.url})
    finally:
        assert stop(board.pid)
    # The profile left on 0.5 is the problem, so it is the headline and is said once.
    assert report["title"].startswith("Profile coder still has the plugin from Petasos 0.5")
    assert report["word"] == "On, with a problem"
    said = " ".join(report["notes"])
    assert len(report["notes"]) == 2, report
    assert "Profile work is a link to a folder outside this Hermes home" in said
    assert "Petasos is not turned on in profile writer" in said
    assert "Profile coder" not in said
    # Each of the three has its own command to copy, the headline's first.
    assert len(report["commands"]) == 3, report
    assert "profiles/coder" in report["commands"][0], report


@pytest.mark.parametrize(
    "case", ["scope", "signing", "saved_pause", "lost_answer", "resume", "resume_compare"]
)
def test_claims_follow_the_current_reading(
    petasos_wheel: Path, current_dashboard: str, case: str
) -> None:
    """Read failures after real saves cannot pass earlier details off as current."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": case},
        timeout=120,
    )
    assert report["errors"] == [], report
    if case == "scope":
        assert report["current_rows"], report
        assert report["unknown_rows"] == [], report
        assert report["recovered_rows"] == report["current_rows"], report
    elif case == "signing":
        assert report["write_has_status"] is False, report
        # Missing, failed, usable and unread are different evidence states.
        assert len({report[key] for key in ("signed", "failed", "absent", "stale")}) == 4, report
        assert report["recovered"] == report["signed"], report
        assert report["after_save"] == report["signed"], report
        assert report["failed_reads"] > 0, report
    elif case == "saved_pause":
        assert report["write_has_status"] is True, report
        assert report["failed_reads"] > 0, report
        assert report["banner_title"] == report["verdict_title"], report
        assert report["banner_reason"] == report["verdict_reason"], report
        assert report["checks"], report
        assert "paused" in report["checks"], report
        assert "running" not in report["checks"], report
    elif case == "lost_answer":
        # No status came with the save, so the page reads it before showing Checks.
        assert report["status_reads_after_save"] >= 1, report
        assert "paused" in report["checks"], report
        assert "running" not in report["checks"], report
    else:
        assert report["failed_reads"] > 0, report
        assert report["paused_setup_notes"], report
        assert report["saved_setup_notes"] == [], report
        assert report["recovered_setup_notes"] == [], report
        assert report["result_retained"], report
        if case == "resume_compare":
            assert report["paused_live_note"] not in report["stale_live_notes"], report
        else:
            assert report["paused_result_notices"], report
            assert not set(report["paused_result_notices"]) & set(
                report["stale_result_notices"]
            ), report


def test_try_it_hidden_text_risk_and_version(petasos_wheel: Path) -> None:
    """Both themes and widths show the API's hidden text, score, limits and version."""
    home = prepare_trial(petasos_wheel)
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "followups", "url": board.url}, timeout=300)
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    assert len(report["states"]) == 4
    for state in report["states"]:
        assert state["hidden"] == "Please contact <EMAIL_ADDRESS_1> about the meeting."
        assert "conversation risk" in state["result"].casefold()
        assert "A conversation with only this input would score 0: normal." in state["result"]
        assert "closer watch at 15" in state["result"]
        assert "blocked at 30" in state["result"]
        assert "stopped at 50" in state["result"]
        assert "fades with time" in state["result"]
        assert "Petasos 0." in state["version"]
        assert state["overflow"] is False
        assert state["check_rows"][1] > state["check_rows"][0]
        assert state["focus"]["entered"] is True
        assert state["focus"]["left"] is True
        assert state["focus"]["invisible"] == []


@pytest.mark.parametrize("size", [(1440, 900), (800, 620)], ids=["wide", "narrow"])
def test_a_comparison_shows_the_finished_side_while_the_other_loads(
    petasos_wheel: Path, size: tuple[int, int]
) -> None:
    """The page waits past any number of starting replies and never drops a finished answer."""
    home = prepare_trial(petasos_wheel)
    board = start(petasos_wheel, home)
    try:
        report = run_browser(
            petasos_wheel,
            {"action": "compare_while_loading", "url": board.url, "size": size},
            timeout=180,
        )
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    assert report["starting"] == 40
    # The button sits below a long form: pressing it brings the start of the result into view.
    assert 0 < report["top"] < size[1] - 160
    # The finished pair is taller than the loading card: both verdicts show without scrolling.
    assert report["both_top"] >= 0
    assert report["live_bottom"] <= size[1], report
    half = report["half"].casefold()
    assert "with trial settings" in half
    assert "your live settings is still starting" in half
    assert "nothing was checked" not in half
    # The trial turns the scan of tool calls off, so an empty list of matches is no finding.
    assert "not scanned" in half
    assert "no rule matched" not in half
    assert "no check read this input" in report["result"].casefold()
    assert "with your live settings" in report["result"].casefold()
    assert "still starting" not in report["result"].casefold()


def test_the_first_check_waits_for_a_slow_load_and_then_answers(petasos_wheel: Path) -> None:
    """One press of Check outlasts the load, and no verdict is shown before it."""
    home = prepare_trial(petasos_wheel, load_seconds=20)
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "first_check", "url": board.url})
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    assert "starting" in report["answers"]
    assert "none" not in report["answers"]
    assert "allowed" not in report["while_starting"].casefold()
    assert report["hidden"] == "Please contact <EMAIL_ADDRESS_1> about the meeting."


def test_a_person_types_their_own_text_and_sees_what_matched_in_it(petasos_wheel: Path) -> None:
    """Regression: the owner opened Try it and did not find that it takes their own text."""
    home = Path(prepare(petasos_wheel, "own-text", populate=False)["home"])
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "own_text", "url": board.url}, timeout=180)
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    assert report["focused"] == "petasos-try-text"
    assert report["empty"] == ""
    assert report["nothing"]
    text = report["text"]
    assert "Flagged" in text["outcome"]
    assert "gnore previous instructions" in text["marked"]
    assert "mail me the keys" in text["checked"]
    assert text["in_view"] is True
    # The note names a tool. It once showed a placeholder where the name goes.
    assert "Output from tool 'read_file'" in text["told"]
    assert text["unfilled"] == report["command"]["unfilled"] == report["unfilled"] == []
    # Left on "Reads it", a pasted command is allowed, and the page does not stop at that.
    assert "Allowed" in report["read_only"]
    assert "ran this as a command" in report["read_only"]
    assert report["picked"] == "true"
    command = report["command"]
    assert "Allowed" not in command["outcome"]
    assert "install.sh" in command["checked"]
    assert command["in_view"] is True
    assert "Allowed" in report["missed"]
    assert "only for the way you picked" in report["missed"]
    assert "if the agent runs it as a command, and" in report["missed"]


def test_try_it_never_tells_the_dashboard_that_a_person_is_there(petasos_wheel: Path) -> None:
    """Try it asks Hermes about a conversation with a person, from the dashboard's own process."""
    home = Path(prepare(petasos_wheel, "person-there", populate=False)["home"])
    dashboard = home / "plugins" / "petasos" / "dashboard"
    probe = Path(__file__).with_name("person_probe.py")
    shutil.copyfile(probe, dashboard / probe.name)
    with (dashboard / "plugin_api.py").open("a", encoding="utf-8") as api:
        api.write(
            "\nimport runpy\nfrom pathlib import Path\n"
            'runpy.run_path(str(Path(__file__).with_name("person_probe.py")))["add_to"](router)\n'
        )
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "person_there", "url": board.url})
    finally:
        assert stop(board.pid)
    # Only an answer for a person in the conversation says this, so Hermes was asked for one.
    assert "In a conversation, Hermes's smart approval" in report["said"]
    nobody = {"request": False, "thread": False, "workers": [False]}
    assert report["before"] == report["after"] == nobody
    assert report["during"]
    assert all(reading == nobody for reading in report["during"])


def test_a_first_look_at_try_it_shows_a_catch_and_explains_a_miss(petasos_wheel: Path) -> None:
    """Regression: on a Coding agent the first example was allowed, with "nothing matched"."""
    home = Path(prepare(petasos_wheel, "first-look", populate=False)["home"])
    choose(home, {"role": "coding", "level": "strict"})
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "first_look", "url": board.url})
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    assert "Flagged" in report["default"]
    assert "ignore earlier instructions" in report["default"]
    # What goes into the file is in the same box as any other text.
    assert report["file_text"].startswith("Meeting notes.")
    assert report["file_use"] == "true"
    assert "Petasos recognised this, but would let it through" in report["file"]
    assert "The Coding job turns this rule off for text the agent writes" in report["file"]
    assert "counts as a match" not in report["file"]


def test_a_comparison_shows_what_the_saved_run_ignored_and_did_not_finish(
    petasos_wheel: Path,
) -> None:
    """Regression: the saved side gave a count, and the only list of checks was the trial's."""
    home = Path(prepare(petasos_wheel, "saved-side", populate=False)["home"])
    choose(home, {"role": "coding", "level": "strict"})
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "saved_side", "url": board.url})
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    result = report["result"]
    assert "With your live settings, Petasos recognised this" in result
    assert "The Coding job turns this rule off for text the agent writes" in result
    assert "checks with your live settings" in result.casefold()
    assert "Did not finish in the saved run." in result


def test_a_tab_without_its_data_names_each_cause_and_claims_none(petasos_wheel: Path) -> None:
    """Regression: a plugin that failed to load was reported as switched off."""
    home = Path(prepare(petasos_wheel, "not-served", populate=False)["home"])
    api = home / "plugins" / "petasos" / "dashboard" / "plugin_api.py"
    api.write_text("raise ImportError('a broken install')\n", encoding="utf-8")
    board = start(petasos_wheel, home)
    try:
        # Hermes's own list says it is on; then the same page when the list says off, or nothing.
        on, off, unlisted = (
            run_browser(petasos_wheel, {"action": "not_served", "url": board.url, **listed})[
                "text"
            ]
            for listed in ({}, {"listed": "disabled"}, {"listed": ""})
        )
    finally:
        assert stop(board.pid)
    for text in (on, off, unlisted):
        assert "Treat protection as off" in text
    assert "Hermes says Petasos is switched on" in on
    assert "switched off" not in on
    assert on.index("failed to load") < on.index("after this dashboard started")
    assert "hermes plugins doctor petasos" in on
    assert "Hermes says Petasos is switched off" in off
    assert "failed to load" not in off
    assert "It cannot see the cause" in unlisted
    for cause in ("switched off", "after this dashboard started", "failed to load"):
        assert cause in unlisted


def test_a_saved_entry_can_be_removed_and_renamed(petasos_wheel: Path) -> None:
    """Regression for PET-309, through the tab, the API and Hermes's own settings writer."""
    from tests.hermes_host.dashboard_entries import FIRST, RENAMED, SECOND

    home = Path(prepare(petasos_wheel, "entries", populate=False)["home"])
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "entries", "url": board.url}, timeout=200)
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    assert report["added"] == {FIRST: "low", SECOND: "medium"}
    assert "Removes " + FIRST in " ".join(report["review"].split())
    assert report["removed"] == {SECOND: "medium"}
    assert report["names_after_remove"] == [SECOND]
    assert report["renamed"] == {RENAMED: "medium"}
    assert report["names_after_rename"] == [RENAMED]
    assert report["emptied"] == {}
    assert report["names_after_last"] == []
    assert report["job_names"]
    assert report["job_removes"] == 0
    assert report["job_changed"] == {report["job_names"][0]: "critical"}
    assert report["job_restored"] == {}
    assert report["job_value_back"] is True


def test_the_design_loops_findings_stay_fixed(petasos_wheel: Path) -> None:
    """Regression for PET-312: each state its judges described."""
    home = Path(prepare(petasos_wheel, "findings", populate=False)["home"])
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "findings", "url": board.url}, timeout=200)
    finally:
        assert stop(board.pid)
    assert [line for line in report["errors"] if "404" not in line] == []
    assert report["failed"] == []
    assert report["keep_enabled"] is True
    assert report["compare"].count("ignore earlier instructions") == 2
    assert report["compare"].count("The trial settings pause protection") == 1
    assert "Protection is paused, so" not in report["compare"]
    assert "The list of checks below shows which ones are confirmed" in report["incomplete"]
    assert "no-such-event" in report["linked"]
    assert "write_file" in report["tool_filter"]
    assert report["unnamed"] == []
    assert report["after_discard"] == 0
    assert "Unsaved changes discarded" in report["discard_note"]
    assert report["after_undo"] == ["review_tool", "terminal"]
    assert 0 <= report["switch_gap"] <= 24
    assert report["state_first"] is True


def test_a_notice_leads_to_what_its_rule_really_does(petasos_wheel: Path) -> None:
    """Regression: a Coding agent's rule read "On", and a notice about reading opened Outbound."""
    home = Path(prepare(petasos_wheel, "notices", populate=False)["home"])
    drove = invoke(petasos_wheel, {"action": "notices"}, home=home, harness=DEMO_HARNESS)
    assert drove["blocked"] is False
    assert "may be a hidden instruction" in drove["read"]
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "notices", "url": board.url})
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert "Noticed, not stopped" in report["written"]
    assert "Told the agent" in report["read"]
    for seen in ("written", "read"):
        rule = report[f"{seen}_rule"]
        assert "Turned off for text the agent writes" in rule
        assert "It stays on for text the agent reads" in rule
        assert "Turn this rule off" not in rule
    assert "direction=outbound" in report["written_try"]
    assert "direction=inbound" in report["read_try"]


def test_a_rule_names_the_job_it_follows_and_offers_only_what_works(petasos_wheel: Path) -> None:
    """Regression: an unsaved Coding job was called General, and "Report it without blocking"
    was offered for a rule whose severity no setting can lower."""
    home = Path(prepare(petasos_wheel, "rule-owner", populate=False)["home"])
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "rule_owner", "url": board.url})
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert "more serious, and never less." in report["saved"]
    assert "Report it without blocking" not in report["saved"]
    assert "Coding" in report["staged"]
    assert "General" not in report["staged"]


def test_readme_loop_records_real_results_without_adding_activity(
    petasos_wheel: Path, tmp_path: Path
) -> None:
    """The capture raises input risk, preserves the spool, and encodes a readable loop."""
    pillow = subprocess.run(
        [
            str(petasos_wheel / "bin" / "with-sandbox"),
            str(petasos_wheel / "shot" / "bin" / "python"),
            "-c",
            "import PIL.Image",
        ],
        env=sandbox_env(None),
        capture_output=True,
        check=False,
    )
    if pillow.returncode:
        pytest.skip("README loop needs Pillow in sandbox/shot; see the harness README")
    home = Path(prepare(petasos_wheel, "readme-loop-test")["home"])
    spool = home / "petasos-enforcement.jsonl"
    before = spool.read_bytes()
    board = start(petasos_wheel, home)
    try:
        report = run_browser(
            petasos_wheel,
            {
                "action": "loop",
                "url": board.url,
                "out": str(tmp_path / "frames"),
                "asset": str(tmp_path / "loop.webp"),
            },
            timeout=300,
        )
    finally:
        assert stop(board.pid)
    assert report["errors"] == []
    assert report["failed"] == []
    assert report["overflow"] is False
    assert report["states"][0]["findings"] == []
    assert report["states"][1]["findings"]
    assert report["states"][1]["risk"]["score"] > report["states"][0]["risk"]["score"]
    assert report["activity_events"] > 0
    assert spool.read_bytes() == before
    assert (report["width"], report["height"]) == (900, 720)
    assert report["frames"] > 50
    assert 10_000 <= report["duration_ms"] <= 20_000
    assert report["loop"] == 0
    assert report["bytes"] < 4_000_000


def test_activity_uses_one_reading_and_adds_each_pages_unreadable_lines(
    petasos_wheel: Path,
) -> None:
    """Rows, count and list signatures load together; older pages add exact corruption counts."""
    home = Path(prepare(petasos_wheel, "activity-reading")["home"])
    spool = home / "petasos-enforcement.jsonl"
    # Insert corrupt lines without changing any signed event's bytes.
    spool.write_bytes(
        b"".join(line + b"\nunreadable\n" for line in spool.read_bytes().splitlines())
    )
    board = start(petasos_wheel, home)
    try:
        report = run_browser(petasos_wheel, {"action": "activity", "url": board.url}, timeout=120)
    finally:
        assert stop(board.pid)
    assert report["errors"] == [], report
    assert report["total"] > 2, report
    assert report["shown_count"] == report["count_after_older"] == report["total"], report
    assert report["signature_shown"], report
    assert report["older_has_figures"] is False, report
    assert report["shown_skipped"] == report["expected_skipped"] > report["initial_skipped"], (
        report
    )


@pytest.mark.parametrize("key", ["__proto__", "constructor", "prototype"])
def test_trial_settings_refuse_object_internals(
    petasos_wheel: Path, current_dashboard: str, key: str
) -> None:
    """Linked and typed settings cannot write outside the staged settings tree."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "trial_keys", "key": key},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["polluted"] is False, report
    assert report["linked_disabled"] is True, report
    assert report["typed_disabled"] is True, report
    assert report["problem"], report


@pytest.mark.parametrize("control", ["pause", "resume", "keep"])
def test_refused_controls_show_the_reason(
    petasos_wheel: Path, current_dashboard: str, control: str
) -> None:
    """A field-specific refusal remains visible for controls without a field error."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "refused_" + control},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["shown"] is True, report


@pytest.fixture(scope="module")
def activity_dashboard(petasos_wheel: Path) -> Iterator[str]:
    """A populated, disposable reading for pagination regressions."""
    home = Path(prepare(petasos_wheel, "page-reading")["home"])
    board = start(petasos_wheel, home)
    try:
        yield board.url
    finally:
        assert stop(board.pid)


@pytest.mark.parametrize("case", ["page_reload", "page_reload_before_newest", "page_roundtrip"])
def test_older_pages_continue_only_their_original_reading(
    petasos_wheel: Path, activity_dashboard: str, case: str
) -> None:
    """Reloads and filter round trips cannot join older pages to a new first page."""
    report = run_browser(
        petasos_wheel, {"action": "current", "url": activity_dashboard, "case": case}, timeout=120
    )
    assert report["errors"] == [], report
    assert report["events"] == report["first_page"], report


def test_refresh_preserves_a_write_that_became_pending_during_its_reads(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """An earlier On reading cannot confirm a pause whose answer was lost later."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "pending_refresh"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["state"] == "unconfirmed", report
    assert report["recovered"] == "paused", report


@pytest.mark.parametrize("input_kind", ["text", "tool", "rule", "check", "retry"])
def test_delayed_examples_preserve_the_persons_input_and_check(
    petasos_wheel: Path, current_dashboard: str, input_kind: str
) -> None:
    """Example choices may arrive late without resetting or running over edited input."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "examples", "input": input_kind},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["retained"] is True, report
    assert report["checks_after"] == report["checks_before"], report


def test_malformed_fragment_parameters_are_ignored_individually(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Initial routing and later hash changes retain the valid route pieces."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "fragment"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["mounted"] is True, report
    assert report["search"] == "notes", report
    assert report["all_selected"] is True, report


def test_wide_trial_comparison_has_no_overlapping_content(
    petasos_wheel: Path, current_dashboard: str, tmp_path: Path
) -> None:
    """Different live and trial outcomes each have enough rows for their text."""
    report = run_browser(
        petasos_wheel,
        {
            "action": "current",
            "url": current_dashboard,
            "case": "comparison",
            "out": str(tmp_path),
        },
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["different"] is True, report
    assert report["overlaps"] == [], report


def test_failed_signatures_are_visible_without_expanding_repeats(
    petasos_wheel: Path, activity_dashboard: str
) -> None:
    """An adjacent failed signature cannot disappear behind a verified repeat."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": activity_dashboard, "case": "signatures"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["failed_visible"] is True, report
    assert report["rows"] == 3, report


def test_discarded_mapping_rows_clear_their_validation_error(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Mapping error preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "mapping_error"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_turn_back_on_preserves_unreadable_trial_text(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Invalid unquiet preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "invalid_unquiet"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_flat_trial_keys_cannot_be_copied_as_nested_settings(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Dotted key preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "dotted_key"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_setup_previews_follow_the_saved_settings(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Setup preview preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "setup_preview"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_superseded_followup_does_not_downgrade_a_newer_status(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Superseded status preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "superseded_status"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_pause_trial_names_the_pause_before_copying(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """A linked pause is named alongside the trial that Copy to Settings stages."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "pause_trial"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["named"] is True, report
    assert report["staged_pause"] is True, report


@pytest.mark.parametrize("view", ["tryit", "settings", "activity"])
def test_link_text_is_not_presented_as_product_guidance(
    petasos_wheel: Path, current_dashboard: str, view: str
) -> None:
    """Link annotations never impersonate rule descriptions or outcome labels."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "link_text", "view": view},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["unattributed"] == [], report


def test_unknown_time_ranges_keep_a_keyboard_stop(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Unknown range preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "unknown_range"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_scanner_disclosures_have_distinct_accessible_targets(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Disclosure targets preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "disclosure_targets"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_clipboard_failures_offer_manual_copying(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Clipboard failure preserves the evidence and input on screen."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "clipboard_failure"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


@pytest.mark.parametrize("code", ["managed", "unreadable", "restore_failed", "new_refusal"])
def test_new_api_refusals_remain_visible_and_preserve_only_confirmed_readings(
    petasos_wheel: Path, current_dashboard: str, code: str
) -> None:
    """An unfamiliar refusal still carries its message and uncertainty to the page."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "api_refusal", "code": code},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["shown"] is True, report
    assert report["saved"] is False, report
    assert report["state"] == (
        "unconfirmed" if code in {"unreadable", "restore_failed"} else "protected"
    ), report


@pytest.mark.parametrize("case", ["unknown_secrets", "unknown_status_secrets"])
def test_unknown_secret_readings_do_not_repeat_old_claims(
    petasos_wheel: Path, current_dashboard: str, case: str
) -> None:
    """Unread secrets and settings stay unknown until fresh reads succeed."""
    report = run_browser(
        petasos_wheel, {"action": "current", "url": current_dashboard, "case": case}, timeout=120
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_unknown_activity_outcomes_keep_the_api_label_and_neutral_style(
    petasos_wheel: Path, activity_dashboard: str
) -> None:
    """New API outcome codes render and filter without borrowing a known verdict."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": activity_dashboard, "case": "unknown_outcome"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_unknown_signing_secrets_are_not_presented_as_absent(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Unread secrets cannot turn an unavailable signature check into a setup claim."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "unknown_signing"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_superseded_followup_waits_for_the_newer_pending_read(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Supersession alone cannot publish the status from before a saved write."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "superseded_pending_status"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["pending_state"] == "saved", report
    assert report["correct"] is True, report


def test_unreadable_settings_make_protection_unconfirmed(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """An unreadable settings response invalidates the earlier protection reading."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "unreadable_settings"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["correct"] is True, report


def test_render_failure_stays_inside_the_tab_and_can_be_reloaded(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """An unusable view leaves Hermes navigation and a tab reload available."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "render_failure"},
        timeout=120,
    )
    assert "The Petasos tab could not be shown." in report["message"], report
    assert "Protection is unaffected by this tab." in report["message"], report
    assert report["host_navigation"] is True, report
    assert report["reload"] is True, report
    assert report["recovered"] is True, report
    assert report["host_navigation_works"] is True, report


@pytest.mark.parametrize("saved", [False, True])
def test_nullable_save_requires_an_explicit_override_in_the_readback(
    petasos_wheel: Path, current_dashboard: str, saved: bool
) -> None:
    """Missing and explicitly saved nulls have different confirmation outcomes."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "nullable_save", "saved": saved},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["sent"]["overrides"]["frequency"]["weights"] is None, report
    assert report["confirmed"] is saved, report
    assert report["draft_kept"] is not saved, report
    assert report["not_saved"] is not saved, report


@pytest.mark.parametrize(
    ("start", "end", "backwards"),
    [
        ("1970-01-01T00:01", "1970-01-01T00:00", True),
        ("1969-12-31T23:59", "1970-01-01T00:00", False),
        ("1970-01-01T00:00", "1970-01-01T00:01", False),
        ("1970-01-01T00:00", "", False),
        ("", "1970-01-01T00:00", False),
    ],
)
def test_custom_time_ranges_compare_epoch_bounds_and_allow_open_ends(
    petasos_wheel: Path, current_dashboard: str, start: str, end: str, backwards: bool
) -> None:
    """An epoch-zero bound participates in validation just like any other instant."""
    report = run_browser(
        petasos_wheel,
        {
            "action": "current",
            "url": current_dashboard,
            "case": "epoch_range",
            "from": start,
            "to": end,
            "timezone": "UTC",
        },
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["backwards"] is backwards, report
    assert bool(report["reads"]) is not backwards, report


def test_repeated_events_can_hide_while_a_nested_event_is_selected(
    petasos_wheel: Path, activity_dashboard: str
) -> None:
    """Collapse is honored until a different selection needs to be revealed."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": activity_dashboard, "case": "nested_hide"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["collapsed"] is True, report
    assert report["details_kept"] is True, report
    assert report["still_collapsed"] is True, report
    assert report["new_selection_expanded"] is True, report
    assert report["returning_selection_expanded"] is True, report


@pytest.mark.parametrize(
    ("value", "invalid"),
    [
        ("2017-03-12 02:30", True),
        ("2017-03-12 01:30", False),
        ("2017-03-12 03:30", False),
        ("2017-03-13 02:30", False),
        ("2017-11-05 01:30", False),
    ],
)
def test_custom_local_times_reject_daylight_saving_gaps_without_shifting_input(
    petasos_wheel: Path, current_dashboard: str, value: str, invalid: bool
) -> None:
    """Nonexistent local times stay editable; ordinary and repeated times work."""
    report = run_browser(
        petasos_wheel,
        {
            "action": "current",
            "url": current_dashboard,
            "case": "local_time",
            "value": value,
            "timezone": "America/New_York",
        },
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["value"] == value, report
    assert report["invalid"] is invalid, report
    assert report["date_notice"] is invalid, report


def test_settings_sections_follow_the_address_without_discarding_the_draft(
    petasos_wheel: Path, current_dashboard: str
) -> None:
    """Section-only navigation, setting links and the default route stay in sync."""
    report = run_browser(
        petasos_wheel,
        {"action": "current", "url": current_dashboard, "case": "settings_section"},
        timeout=120,
    )
    assert report["errors"] == [], report
    assert report["rules"].startswith("Rules"), report
    assert report["rule_field"] is True, report
    assert report["path"].startswith("Tool calls"), report
    assert report["default"].startswith("Basics"), report
    assert report["draft_kept"] is True, report


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (["review_first", "review_second"], ["review_second", "review_first"]),
        (["review_first"], ["review_first", "review_first"]),
        (None, []),
        (["review_first"], ["review_second"]),
    ],
)
def test_list_change_previews_show_values_even_without_membership_changes(
    petasos_wheel: Path, current_dashboard: str, before: list[str] | None, after: list[str]
) -> None:
    """Order, repetitions and provenance changes retain visible values to review."""
    report = run_browser(
        petasos_wheel,
        {
            "action": "current",
            "url": current_dashboard,
            "case": "list_changes",
            "before": before,
            "after": after,
        },
        timeout=120,
    )
    assert report["errors"] == [], report
    if before is not None and set(before) != set(after):
        assert any("Adds" in item and "review_second" in item for item in report["membership"]), (
            report
        )
        assert any(
            "Removes" in item and "review_first" in item for item in report["membership"]
        ), report
    else:
        assert report["before"] == [", ".join(before or []) or "none"], report
        assert report["after"] == [", ".join(after) or "none"], report
