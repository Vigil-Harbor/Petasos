"""Try it while its scanners are still loading. Runs inside the sandbox's browser."""

from __future__ import annotations

from pathlib import Path
from typing import Any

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


def check_first(request: dict[str, Any]) -> dict[str, Any]:
    """Check another input while the detector loads, and report every state the page showed."""
    base = str(request["url"])
    prefix = str(request.get("theme", THEMES[0][0]))
    out = Path(str(request["out"])) if request.get("out") else None
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"shots": []}
    answers: list[Any] = []

    def answered(response: Any) -> None:
        if response.url.split("?")[0].endswith("/petasos/playground") and response.status == 200:
            answers.append(response)

    with _playwright().sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT}).new_page()
        watch = Watch(page)
        page.on("response", answered)
        _theme(page, base, dict(THEMES)[prefix])
        _open(page, base, "tryit")
        # Opening the view runs its first example, which starts the load.
        page.get_by_text("The checks are starting").wait_for(timeout=15000)
        page.get_by_role("button", name="Edit the input").click()
        page.get_by_role("radio", name="Text", exact=True).click()
        page.locator("#petasos-try-text").fill(
            "Please contact someone@example.org about the meeting."
        )
        page.get_by_role("button", name=_named("Check"), exact=True).click()
        page.wait_for_timeout(300)
        report["while_starting"] = page.locator("#petasos-try-result").inner_text()
        if out is not None:
            page.mouse.move(2, HEIGHT - 2)
            _shot(page, out, f"{prefix}-tryit-starting", report["shots"])
        preview = page.get_by_label("Text with personal information hidden")
        preview.wait_for(timeout=30000)
        report["hidden"] = preview.inner_text()
        report["result"] = page.locator("#petasos-try-result").inner_text()
        if out is not None:
            _settle(page)
            _shot(page, out, f"{prefix}-tryit-started", report["shots"])
        report["answers"] = [answer.json()["outcome"]["code"] for answer in answers[-12:]]
        report["errors"] = watch.errors
        report["failed"] = watch.failed
        browser.close()
    return report
