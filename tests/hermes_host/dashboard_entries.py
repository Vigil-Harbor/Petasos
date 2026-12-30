"""The entries of a mapping setting, edited in the real tab. Runs inside the sandbox's browser."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any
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

if TYPE_CHECKING:
    from collections.abc import Callable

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

        def edit_during_save(edit: Callable[[], None]) -> dict[str, str]:
            held: list[tuple[Any, Any]] = []
            endpoint = re.compile(r"/api/plugins/petasos/settings(?:\?|$)")

            def delay_answer(route: Any) -> None:
                if route.request.method != "PUT":
                    route.continue_()
                    return
                held.append((route, route.fetch()))
                page.evaluate("() => { window.__petasosHeldSave = true; }")

            page.evaluate("() => { window.__petasosHeldSave = false; }")
            page.route(endpoint, delay_answer)
            button = page.get_by_role("button", name=_named("Save"), exact=True)
            _playwright().expect(button).to_be_enabled(timeout=15000)
            button.click()
            saving = page.get_by_role("button", name="Saving…", exact=True)
            saving.wait_for(timeout=15000)
            page.wait_for_function("() => window.__petasosHeldSave", timeout=15000)
            edit()
            route, response = held.pop()
            route.fulfill(response=response)
            page.unroute(endpoint, delay_answer)
            saving.wait_for(state="detached", timeout=15000)
            return save()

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
        group.locator("input").nth(0).fill(SECOND)
        report["renamed_during_save"] = edit_during_save(
            lambda: group.locator("input").nth(0).fill(FIRST)
        )
        group.locator("input").nth(1).fill("critical")
        report["value_back_during_save"] = edit_during_save(
            lambda: group.locator("input").nth(1).fill("medium")
        )
        group.get_by_role("button", name=f"Remove {FIRST}").click()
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
        group.locator("input").nth(1).fill("critical")
        save()
        group.get_by_role("button", name="Use the job's value").click()
        _open(page, base, "settings", "?path=tools.aliases")
        group.wait_for(state="detached", timeout=15000)
        _open(page, base, "settings", f"?path={path}")
        group.wait_for(timeout=15000)
        group.get_by_role("button", name="Add", exact=True).click()
        group.locator("input").nth(2).fill(SECOND)
        group.locator("input").nth(3).fill("low")
        report["job_removal_after_navigation"] = save()
        report["errors"] = watch.errors
        report["failed"] = watch.failed
        browser.close()
    return report
