"""The 2026-11-23 design loop's findings, in the real tab. Runs in the sandbox's browser."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from tests.hermes_host.capture_browser import (
    HEIGHT,
    THEMES,
    WIDTH,
    Watch,
    _named,
    _open,
    _playwright,
    _settle,
    _shot,
    _theme,
)

_ALIASES = '[aria-labelledby="petasos-field-tools-aliases-label"]'
_LISTS = {
    "activity": ("Outcome", "Kind", "Tool", "Conversation", "Rule severity"),
    "settings": ("Job", "Strictness"),
}


def check_findings(request: dict[str, Any]) -> dict[str, Any]:
    """Put the tab in each state a finding describes and report what it shows."""
    base = str(request["url"])
    prefix = str(request.get("theme", THEMES[0][0]))
    out = Path(str(request["out"])) if request.get("out") else None
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"shots": []}
    with _playwright().sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT}).new_page()
        watch = Watch(page)
        _theme(page, base, dict(THEMES)[prefix])

        def picture(name: str) -> None:
            if out is not None:
                _settle(page, 300)
                _shot(page, out, f"{prefix}-{name}", report["shots"])

        # Keep writes the job and the strictness. A lock on another setting leaves it usable.
        def pinned(route: Any) -> None:
            response = route.fetch()
            body = response.json()
            body["chosen"] = []
            body["locked"] = {
                "known": True,
                "stored": ["enabled"],
                "settings": [],
                "plugin": False,
            }
            route.fulfill(response=response, json=body)

        settings = re.compile(r"/api/plugins/petasos/settings(?:\?|$)")
        page.route(settings, pinned)
        page.reload(wait_until="domcontentloaded")
        keep = page.get_by_role("button", name=re.compile("^Keep ", re.IGNORECASE))
        keep.wait_for(timeout=15000)
        report["keep_enabled"] = keep.is_enabled()
        page.unroute(settings)

        # A pause belongs to the trial that ran, not to the editor beside it.
        paused = {"enabled": False, "overrides": {"rules": {"confidence_floor": 0.1}}}
        _open(page, base, "tryit", "?example=notes&settings=" + quote(json.dumps(paused)))
        compare = page.locator(".petasos-compare")
        compare.wait_for(timeout=20000)
        report["compare"] = compare.inner_text()
        picture("compare")

        # Only the live run was cut short: its own checks are listed.
        def cut_live(route: Any) -> None:
            response = route.fetch()
            body = response.json()
            if "settings" not in (route.request.post_data_json or {}):
                body["checks_incomplete"] = True
            route.fulfill(response=response, json=body)

        trial = re.compile(r"/api/plugins/petasos/playground(?:\?|$)")
        page.route(trial, cut_live)
        page.get_by_role("button", name=_named("Check with trial settings")).click()
        page.get_by_text("Checks with your live settings", exact=True).wait_for(timeout=20000)
        report["incomplete"] = page.locator("#petasos-try-result").inner_text()
        page.unroute(trial)

        # An event that a link opened shows on a home with nothing else to list.
        _open(page, base, "activity", "?event=no-such-event&range=all")
        page.locator(".petasos-detail").wait_for(timeout=15000)
        report["linked"] = page.locator(".petasos-detail").inner_text()

        # A filter value that this range has none of stays selected.
        _open(page, base, "activity", "?tool=write_file&range=all")
        page.locator("#petasos-filter-tool").wait_for(timeout=15000)
        report["tool_filter"] = page.locator("#petasos-filter-tool").inner_text()

        # Every list answers to its label, for a screen reader and for a click.
        report["unnamed"] = []
        for view, names in _LISTS.items():
            _open(page, base, view)
            for name in names:
                if view == "activity" and not page.locator("#petasos-filter-selects").count():
                    page.get_by_role("button", name="Filters", exact=True).click()
                found = page.get_by_role("combobox", name=name, exact=True)
                if not found.count():
                    page.wait_for_timeout(1000)
                if found.count() != 1:
                    report["unnamed"].append(f"{view}: {name}")

        # Undo brings back what was typed, the unreadable part included.
        _open(page, base, "settings", "?path=tools.aliases")
        expert = page.locator("#petasos-expert")
        group = page.locator(_ALIASES)
        if not group.count():
            expert.click()
        group.wait_for(timeout=15000)
        group.get_by_role("button", name="Add", exact=True).click()
        group.locator("input").nth(0).fill("review_tool")
        group.locator("input").nth(1).fill("terminal")
        page.locator("#petasos-row-rules\\.confidence_floor, .petasos-sections").first.wait_for()
        page.get_by_role("button", name="Discard all unsaved changes").click()
        page.get_by_text("Unsaved changes discarded", exact=True).wait_for(timeout=5000)
        page.wait_for_timeout(400)
        report["after_discard"] = group.locator("input").count()
        report["discard_note"] = page.locator(".petasos-settings").inner_text()
        page.get_by_role("button", name=_named("Undo")).first.click()
        page.wait_for_timeout(400)
        report["after_undo"] = [
            group.locator("input").nth(i).input_value()
            for i in range(group.locator("input").count())
        ]
        page.get_by_role("button", name="Discard all unsaved changes").click()

        # A switch stands beside the line that says what it is set to.
        row = page.locator("#petasos-row-tools\\.enabled, .petasos-field-inline").first
        row.scroll_into_view_if_needed()
        switch = row.locator("[role=switch]").bounding_box()
        state = row.locator(".petasos-provenance").bounding_box()
        report["switch_gap"] = state["x"] - (switch["x"] + switch["width"])
        picture("switch")

        # Phone width: the state is read before the control that pauses it.
        page.set_viewport_size({"width": 390, "height": 844})
        _open(page, base, "overview")
        title = page.locator("#petasos-verdict-title").bounding_box()
        pause = page.locator("#petasos-protection-action").bounding_box()
        report["state_first"] = title["y"] < pause["y"]
        picture("phone-overview")

        report["errors"] = watch.errors
        report["failed"] = [line for line in watch.failed if "no-such-event" not in line]
        browser.close()
    return report
