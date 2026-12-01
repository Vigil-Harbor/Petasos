"""Exercise the tab's integrated Activity response through the real dashboard."""

from __future__ import annotations

import re
from typing import Any

from tests.hermes_host.capture_browser import HEIGHT, WIDTH, _named, _open, _playwright, _settle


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
