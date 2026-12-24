"""Exercise the tab's integrated Activity response through the real dashboard."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from tests.hermes_host.capture_browser import (
    HEIGHT,
    THEMES,
    WIDTH,
    _named,
    _open,
    _playwright,
    _settle,
    _shot,
    _theme,
)


def check_rule_owner(request: dict[str, Any]) -> dict[str, Any]:
    """A hidden-instruction rule under the General job, then with Coding picked and not saved."""
    out = Path(str(request["out"])) if request.get("out") else None
    report: dict[str, Any] = {"errors": [], "shots": []}
    rule = "petasos.syntactic.injection.ignore-previous"
    with _playwright().sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        page.on("pageerror", lambda error: report["errors"].append(str(error)))
        _open(page, str(request["url"]), "settings", f"?rule={rule}")
        helper = page.locator(".petasos-rule-helper")
        helper.get_by_text("These settings do not let this rule").wait_for()
        report["saved"] = helper.inner_text()
        page.locator(".petasos-sections").get_by_role("button", name=re.compile("^Basics")).click()
        page.locator("#petasos-basic-role").click()
        page.get_by_role("option", name=re.compile("^Coding")).click()
        helper.get_by_text("Turned off for text the agent writes").wait_for()
        helper.get_by_text("Checking what can be changed").wait_for(state="detached")
        report["staged"] = helper.inner_text()
        if out is not None:
            out.mkdir(parents=True, exist_ok=True)
            _settle(page)
            _shot(page, out, "rule-unsaved-job", report["shots"])
        browser.close()
    return report


def check_notices(request: dict[str, Any]) -> dict[str, Any]:
    """Open each notice, then its rule's settings and its rule in Try it."""
    base = str(request["url"])
    prefix = str(request.get("theme", THEMES[0][0]))
    out = Path(str(request["out"])) if request.get("out") else None
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"errors": [], "shots": []}

    def shot(name: str) -> None:
        _settle(page)
        if out is not None:
            _shot(page, out, f"{prefix}-{name}", report["shots"])

    with _playwright().sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        page.on("pageerror", lambda error: report["errors"].append(str(error)))
        _theme(page, base, dict(THEMES)[prefix])
        for name, words in (("written", "something the agent wrote"), ("read", "a file it read")):
            _open(page, base, "activity", "?range=all")
            page.locator(".petasos-event").filter(has_text=words).first.click()
            page.get_by_role("button", name=_named("Try this rule")).wait_for()
            shot(f"notice-{name}")
            report[name] = page.locator(".petasos-view").inner_text()
            page.get_by_role("button", name=_named("Rule settings")).click()
            helper = page.locator(".petasos-rule-helper")
            helper.get_by_text("Checking what can be changed").wait_for(state="detached")
            shot(f"notice-{name}-rule")
            report[f"{name}_rule"] = helper.inner_text()
            page.go_back()
            page.get_by_role("button", name=_named("Try this rule")).click()
            page.wait_for_url(re.compile("tryit"))
            report[f"{name}_try"] = page.url
        browser.close()
    return report


def check_activity(request: dict[str, Any]) -> dict[str, Any]:
    """Read small real pages while the retired summary endpoint is unavailable."""
    report: dict[str, Any] = {"errors": []}
    pages: list[dict[str, Any]] = []
    sync = _playwright()
    with sync.sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        page.on("pageerror", lambda error: report["errors"].append(str(error)))

        def activity(route: Any) -> None:
            # Limit the real API page so pagination is exercised with the small
            # demonstration record. No rows or figures are fabricated here.
            url = re.sub(r"([?&])limit=\d+", r"\g<1>limit=2", route.request.url)
            response = route.fetch(url=url)
            body = response.json()
            pages.append(body)
            route.fulfill(response=response, json=body)

        page.route(re.compile(r"/api/plugins/petasos/activity\?"), activity)
        page.route(
            re.compile(r"/api/plugins/petasos/activity/summary(?:\?|$)"),
            lambda route: route.fulfill(status=404, json={"detail": "Removed"}),
        )
        _open(page, str(request["url"]), "activity", "?range=all")
        page.locator(".petasos-count").wait_for()
        _settle(page, 50)
        first = pages[-1]
        report["total"] = first["summary"]["total"]
        report["shown_count"] = int(page.locator(".petasos-count").inner_text().split()[0])
        report["signature_label"] = first["summary"]["integrity"]["label"]
        report["signature_shown"] = (
            page.get_by_text(report["signature_label"], exact=True).count() > 0
        )
        report["initial_skipped"] = first["skipped_lines"]
        page.get_by_role("button", name=_named("Show older events")).click()
        page.get_by_role("button", name=_named("Reload from the newest")).wait_for()
        _settle(page, 50)
        older = pages[-1]
        report["older_has_figures"] = older["summary"] is not None
        report["expected_skipped"] = first["skipped_lines"] + older["skipped_lines"]
        warning = page.locator(".petasos-listbar-count .petasos-strong").inner_text()
        number = re.search(r"\d+", warning)
        assert number is not None, warning
        report["shown_skipped"] = int(number[0])
        report["count_after_older"] = int(page.locator(".petasos-count").inner_text().split()[0])
        browser.close()
    return report
