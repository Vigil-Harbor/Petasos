"""The entries of a mapping setting, edited in the real tab. Runs inside the sandbox's browser."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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

FIRST = "petasos.syntactic.command.pipe-to-shell"
SECOND = "petasos.syntactic.command.recursive-delete"
RENAMED = "petasos.syntactic.command.*"


def edit_entries(request: dict[str, Any]) -> dict[str, Any]:
    """Add two severities, remove one, rename the other, and read each result back."""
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
        path = "rules.severity_overrides"
        group = page.locator(f'[aria-labelledby="petasos-field-{path.replace(".", "-")}-label"]')

        def stored() -> dict[str, str]:
            body = page.evaluate(
                "() => window.__HERMES_PLUGIN_SDK__.fetchJSON('/api/plugins/petasos/settings')"
            )
            held: dict[str, str] = (
                body["stored"]["overrides"].get("rules", {}).get("severity_overrides", {})
            )
            return held

        def names() -> list[str]:
            rows = group.locator(".petasos-maprow:not(.petasos-maprow-head)")
            return [
                rows.nth(at).locator("input").first.input_value() for at in range(rows.count())
            ]

        def picture(name: str) -> None:
            if out is not None:
                _settle(page, 300)
                group.evaluate("e => e.scrollIntoView({block: 'center'})")
                _shot(page, out, f"{prefix}-entries-{name}", report["shots"])

        def save() -> dict[str, str]:
            button = page.get_by_role("button", name=_named("Save"), exact=True)
            _playwright().expect(button).to_be_enabled(timeout=15000)
            with page.expect_response(
                lambda response: (
                    response.request.method == "PUT"
                    and urlsplit(response.url).path.endswith("/api/plugins/petasos/settings")
                    and response.status == 200
                ),
                timeout=15000,
            ):
                button.click()
            page.get_by_text("Changed, not saved").wait_for(state="detached", timeout=15000)
            return stored()

        _open(page, base, "settings", f"?path={path}")
        expert = page.locator("#petasos-expert")
        if not group.count() and expert.count():
            expert.click()
        group.wait_for(timeout=15000)
        for at, (name, value) in enumerate(((FIRST, "low"), (SECOND, "medium"))):
            group.get_by_role("button", name="Add", exact=True).click()
            group.locator("input").nth(at * 2).fill(name)
            group.locator("input").nth(at * 2 + 1).fill(value)
        report["added"] = save()
        picture("saved")
        group.get_by_role("button", name=f"Remove {FIRST}").click()
        page.get_by_role("button", name="1 unsaved change", exact=True).click()
        report["review"] = page.locator("#petasos-change-sheet").inner_text()
        picture("removing")
        report["removed"] = save()
        report["names_after_remove"] = names()
        group.locator("input").nth(0).fill(RENAMED)
        report["renamed"] = save()
        report["names_after_rename"] = names()
        group.get_by_role("button", name=f"Remove {RENAMED}").click()
        report["emptied"] = save()
        report["names_after_last"] = names()

        # The Coding job brings an entry of its own, which cannot be removed from here.
        page.evaluate(
            """() => window.__HERMES_PLUGIN_SDK__.fetchJSON('/api/plugins/petasos/settings', {
              method: 'PUT', headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({role: 'coding'})})"""
        )
        page.reload(wait_until="domcontentloaded")
        _open(page, base, "settings", f"?path={path}")
        if not group.count() and expert.count():
            expert.click()
        group.wait_for(timeout=15000)
        report["job_names"] = names()
        report["job_removes"] = group.get_by_role("button", name="Remove").count()
        was = group.locator("input").nth(1).input_value()
        group.locator("input").nth(1).fill("critical")
        report["job_changed"] = save()
        picture("job")
        group.get_by_role("button", name="Use the job's value").click()
        report["job_restored"] = save()
        report["job_value_back"] = group.locator("input").nth(1).input_value() == was
        report["errors"] = watch.errors
        report["failed"] = watch.failed
        browser.close()
    return report
