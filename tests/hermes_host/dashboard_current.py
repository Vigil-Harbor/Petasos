"""Exercise current-reading claims with failed status reads in the real tab."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from tests.hermes_host.capture_browser import (
    HEIGHT,
    TOOK_PART,
    WIDTH,
    _enter,
    _named,
    _open,
    _playwright,
    _settle,
    _shot,
)
from tests.hermes_host.dashboard_server import TOKEN


def check_current(request: dict[str, Any]) -> dict[str, Any]:
    """Inject only status facts/failures; saves still go through real Hermes."""
    if request["case"] in {
        "trial_keys",
        "refused_pause",
        "refused_resume",
        "refused_keep",
        "page_reload",
        "page_reload_before_newest",
        "page_roundtrip",
        "pending_refresh",
        "examples",
        "fragment",
        "comparison",
        "signatures",
        "mapping_error",
        "invalid_unquiet",
        "dotted_key",
        "setup_preview",
        "superseded_status",
        "superseded_pending_status",
        "pause_trial",
        "link_text",
        "unknown_range",
        "disclosure_targets",
        "clipboard_failure",
        "api_refusal",
        "unknown_secrets",
        "unknown_status_secrets",
        "unreadable_settings",
        "unknown_outcome",
        "unknown_signing",
        "render_failure",
        "nullable_save",
        "epoch_range",
        "nested_hide",
        "local_time",
        "settings_section",
        "list_changes",
    }:
        return check_regression(request)
    base = str(request["url"])
    case = request["case"]
    report: dict[str, Any] = {"errors": [], "failed_reads": 0, "status_reads": 0}
    state: dict[str, Any] = {"fail": False, "unknown": False, "secret": "signed", "lose": False}
    state["profiles"] = []
    sync = _playwright()
    with sync.sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        page.on("pageerror", lambda error: report["errors"].append(str(error)))
        reset = page.request.put(
            base + "/api/plugins/petasos/settings",
            headers={"X-Hermes-Session-Token": TOKEN},
            data={"enabled": True},
        )
        assert reset.ok, reset.text()

        def status(route: Any) -> None:
            if state["fail"]:
                report["failed_reads"] += 1
                route.fulfill(status=503, json={"detail": "Injected status read failure"})
                return
            report["status_reads"] += 1
            response = route.fetch()
            body = response.json()
            if state["unknown"]:
                body["switches"]["hermes"]["on"] = None
            body["doctor"]["checks"] += state["profiles"]
            if any(check["status"] == "warn" for check in state["profiles"]):
                body["doctor"]["verdict"] = "protected_with_warnings"
            if state["secret"] != "signed":
                body["record_signing"]["signed"] = False
                checks = body["doctor"]["checks"]
                if state["secret"] == "absent":
                    body["doctor"]["checks"] = [c for c in checks if c["id"] != "session_secret"]
                else:
                    body["doctor"]["verdict"] = "protected_with_warnings"
                    for item in checks:
                        if item["id"] == "session_secret":
                            item["status"] = "warn"
            route.fulfill(response=response, json=body)

        def write_response(route: Any) -> None:
            if state["lose"] and route.request.method == "PUT":
                # Hermes saves the change; only its answer is lost.
                state["lose"] = False
                route.fetch()
                route.fulfill(status=502, json={"detail": "Injected lost answer"})
                return
            response = route.fetch()
            body = response.json()
            if state["fail"] and case != "saved_pause":
                body["status"] = None
                body["status_reason"] = "status_unavailable"
            if route.request.method == "PUT":
                report["write_has_status"] = body.get("status") is not None
            route.fulfill(response=response, json=body)

        page.route(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), write_response)
        page.route(re.compile(r"/api/plugins/petasos/status(?:\?|$)"), status)
        _open(page, base, "overview")
        page.locator(".petasos-verdict [data-petasos-state=protected]").wait_for()

        def refresh(code: str) -> None:
            # Two states can share a chip, so the chip alone does not say the answer is in.
            with page.expect_response(re.compile(r"/api/plugins/petasos/status(?:\?|$)")):
                page.get_by_role("button", name="Refresh now").click()
            page.locator(f".petasos [data-petasos-state={code}]").first.wait_for()
            _settle(page, 50)

        def pause() -> None:
            page.get_by_role("button", name=_named("Pause protection")).click()
            page.get_by_role("alertdialog").get_by_role("button", name=_named("Pause")).click()
            page.locator(".petasos-verdict [data-petasos-state=paused]").wait_for()
            _settle(page, 50)

        def signing_line() -> str:
            return str(
                page.locator("dt")
                .filter(has_text=_named("Session secret"))
                .locator("xpath=following-sibling::dd[1]")
                .inner_text()
            )

        if case == "scope":
            panel = page.locator(".petasos-verdict")
            report["current_rows"] = panel.locator(".petasos-coverage dt").all_text_contents()
            state["unknown"] = True
            refresh("unknown")
            report["unknown_rows"] = panel.locator(".petasos-coverage dt").all_text_contents()
            state["unknown"] = False
            refresh("protected")
            report["recovered_rows"] = panel.locator(".petasos-coverage dt").all_text_contents()
        elif case == "profiles":
            panel = page.locator(".petasos-verdict")

            def reading() -> dict[str, Any]:
                return {
                    "title": panel.locator(".petasos-verdict-title").inner_text(),
                    "state": panel.locator("[data-petasos-state]").first.inner_text(),
                    "notes": panel.locator("[data-petasos-profile] p").all_inner_texts(),
                    "commands": panel.locator(".petasos-command-text").all_inner_texts(),
                }

            report["none"] = reading()
            state["profiles"] = [request["linked"]]
            refresh("protected")
            report["linked"] = reading()
            state["profiles"] = [request["linked"], request["old"]]
            refresh("warn")
            report["old"] = reading()
            state["profiles"] = [request["other_warning"], request["old"]]
            refresh("warn")
            report["behind"] = reading()
            if request.get("out"):
                state["profiles"] = [request["linked"], request["old"]]
                refresh("warn")
                _shot(page, Path(request["out"]), "teal-overview-profiles", [])
                state["profiles"] = [request["linked"]]
                refresh("protected")
                _shot(page, Path(request["out"]), "teal-overview-linked-profile", [])
        elif case == "signing":
            _open(page, base, "settings")
            page.locator("#petasos-basic-enabled").wait_for()
            report["signed"] = signing_line()
            state["secret"] = "failed"
            refresh("warn")
            report["failed"] = signing_line()
            state["secret"] = "absent"
            refresh("protected")
            report["absent"] = signing_line()
            state["secret"] = "signed"
            refresh("protected")
            report["recovered"] = signing_line()
            # A saved response with null status cannot repeat an earlier signing claim.
            state["fail"] = True
            assert (
                page.evaluate("() => fetch('/api/plugins/petasos/status').then(r => r.status)")
                == 503
            )
            page.locator("#petasos-basic-enabled").click()
            page.get_by_role("button", name=_named("Save")).click()
            page.locator(".petasos-statechip [data-petasos-state=paused]").wait_for()
            _settle(page, 50)
            report["stale"] = signing_line()
            state["fail"] = False
            refresh("paused")
            report["after_save"] = signing_line()
        elif case == "saved_pause":
            state["fail"] = True
            assert (
                page.evaluate("() => fetch('/api/plugins/petasos/status').then(r => r.status)")
                == 503
            )
            pause()
            report["checks"] = page.locator("#petasos-checks [data-petasos-state]").evaluate_all(
                "nodes => nodes.map(node => node.getAttribute('data-petasos-state'))"
            )
            panel = page.locator(".petasos-verdict")
            report["verdict_title"] = panel.locator(".petasos-verdict-title").inner_text()
            report["verdict_reason"] = panel.locator(".petasos-verdict-reason").inner_text()
            _open(page, base, "settings")
            banner = page.locator(".petasos > .petasos-notice").filter(
                has=page.get_by_role("button", name=_named("Resume"))
            )
            report["banner_title"] = banner.locator(".petasos-notice-title").inner_text()
            report["banner_reason"] = banner.locator(".petasos-notice-body").inner_text()
        elif case == "lost_answer":
            state["lose"] = True
            before = report["status_reads"]
            pause()
            report["status_reads_after_save"] = report["status_reads"] - before
            report["checks"] = page.locator("#petasos-checks [data-petasos-state]").evaluate_all(
                "nodes => nodes.map(node => node.getAttribute('data-petasos-state'))"
            )
        else:
            pause()
            note = page.locator(".petasos-setup [role=status]")
            report["paused_setup_notes"] = note.all_text_contents()
            params = "?example=notes"
            if case == "resume_compare":
                params += "&settings=" + quote(json.dumps({"role": "coding"}))
            _open(page, base, "tryit", params)
            result = page.locator("#petasos-try-result")
            result.get_by_role("button", name=TOOK_PART).wait_for()
            _settle(page, 50)
            if case == "resume_compare":
                live_note = result.locator("[data-petasos-run=live] .petasos-compare-note").last
                report["paused_live_note"] = live_note.inner_text()
            else:
                report["paused_result_notices"] = result.locator(
                    ".petasos-notice-title"
                ).all_text_contents()
            state["fail"] = True
            assert (
                page.evaluate("() => fetch('/api/plugins/petasos/status').then(r => r.status)")
                == 503
            )
            page.locator(".petasos > .petasos-notice").get_by_role(
                "button", name=_named("Resume")
            ).click()
            page.locator(".petasos-statechip [data-petasos-state=saved]").wait_for()
            _settle(page, 50)
            report["stale_result_notices"] = result.locator(
                ".petasos-notice-title"
            ).all_text_contents()
            report["result_retained"] = result.get_by_role("button", name=TOOK_PART).count() > 0
            if case == "resume_compare":
                report["stale_live_notes"] = result.locator(
                    "[data-petasos-run=live] .petasos-compare-note"
                ).all_text_contents()
            _open(page, base, "overview")
            report["saved_setup_notes"] = note.all_text_contents()
            state["fail"] = False
            refresh("protected")
            report["recovered_setup_notes"] = note.all_text_contents()
        browser.close()
    return report


def other_profiles(request: dict[str, Any]) -> dict[str, Any]:
    """What Overview says of the other profiles, with nothing put into the answer."""
    with _playwright().sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        _open(page, str(request["url"]), "overview")
        panel = page.locator(".petasos-verdict")
        panel.locator("[data-petasos-profile]").first.wait_for()
        report = {
            "title": panel.locator(".petasos-verdict-title").inner_text(),
            "word": panel.locator("[data-petasos-state]").first.inner_text(),
            "notes": panel.locator("[data-petasos-profile] p").all_inner_texts(),
            "commands": panel.locator("code").all_inner_texts(),
        }
        if request.get("out"):
            _shot(page, Path(request["out"]), "teal-overview-real-profiles", [])
        browser.close()
    return report


def check_regression(request: dict[str, Any]) -> dict[str, Any]:
    """Drive regressions through the real mounted tab and its browser controls."""
    base = str(request["url"])
    case = request["case"]
    report: dict[str, Any] = {"errors": []}
    overrides: dict[str, Any]
    sync = _playwright()
    with sync.sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        page = browser.new_page(
            viewport={"width": WIDTH, "height": HEIGHT},
            timezone_id=request.get("timezone"),
        )
        page.on("pageerror", lambda error: report["errors"].append(str(error)))
        _open(page, base, "overview")
        page.locator(".petasos-verdict").wait_for()
        if case in {
            "pending_refresh",
            "examples",
            "setup_preview",
            "superseded_status",
            "superseded_pending_status",
            "comparison",
        }:
            reset = page.request.put(
                base + "/api/plugins/petasos/settings",
                headers={"X-Hermes-Session-Token": TOKEN},
                data={"enabled": True, "role": "general"},
            )
            assert reset.ok, reset.text()
            page.get_by_role("button", name="Refresh now").click()
            page.locator(".petasos-verdict [data-petasos-state=protected]").wait_for()
            _settle(page, 50)
            page.evaluate(_FETCH_GATES)
        if case == "list_changes":
            before = request["before"]
            if before is None:
                reset = page.request.delete(
                    base + "/api/plugins/petasos/overrides/tools.exempt",
                    headers={"X-Hermes-Session-Token": TOKEN},
                )
            else:
                reset = page.request.put(
                    base + "/api/plugins/petasos/settings",
                    headers={"X-Hermes-Session-Token": TOKEN},
                    data={"overrides": {"tools": {"exempt": before}}},
                )
            assert reset.ok, reset.text()
            page.get_by_role("button", name="Refresh now").click()
            page.wait_for_timeout(300)
            candidate = {"overrides": {"tools": {"exempt": request["after"]}}}
            _open(page, base, "tryit", "?settings=" + quote(json.dumps(candidate)))
            page.get_by_role("button", name=_named("Copy to Settings")).click()
            changes = page.get_by_role("button", name=re.compile(r"^Review \d+ unsaved change"))
            changes.wait_for()
            if changes.get_attribute("aria-expanded") != "true":
                changes.click()
            row = page.locator(".petasos-change").filter(has_text="tools.exempt")
            row.wait_for()
            report["before"] = row.locator(".petasos-before").all_text_contents()
            report["after"] = row.locator(".petasos-after").all_text_contents()
            report["membership"] = row.locator(".petasos-diff li").all_text_contents()
        elif case == "settings_section":
            _open(page, base, "settings", "?section=basics")
            page.locator("#petasos-basic-enabled").click()
            _open(page, base, "settings", "?section=rules")
            report["rules"] = page.locator('.petasos-sections [aria-current="page"]').inner_text()
            report["rule_field"] = (
                page.locator("#petasos-field-rules-confidence_floor").count() > 0
            )
            _open(page, base, "settings", "?path=tools.aliases")
            report["path"] = page.locator('.petasos-sections [aria-current="page"]').inner_text()
            _open(page, base, "settings")
            report["default"] = page.locator(
                '.petasos-sections [aria-current="page"]'
            ).inner_text()
            report["draft_kept"] = (
                page.get_by_role("button", name=re.compile("^Discard all")).count() > 0
            )
        elif case == "local_time":
            _open(page, base, "activity", "?range=custom")
            field = page.locator("#petasos-from")
            field.fill(request["value"])
            field.press("Tab")
            page.wait_for_timeout(300)
            report["value"] = field.input_value()
            report["invalid"] = field.get_attribute("aria-invalid") == "true"
            report["date_notice"] = (
                page.get_by_text("A date in the time range cannot be read", exact=True).count() > 0
            )
        elif case == "nested_hide":
            _open(page, base, "activity", "?range=all")
            # One blocked call can be a group of two records; this needs two rows under the first.
            group = (
                page.locator(".petasos-event-group")
                .filter(has_text=re.compile(r"(?:Show all|Hide the) (?:[3-9]|[1-9]\d)"))
                .first
            )
            group.get_by_role("button", name=re.compile("^Show all")).click()
            nested = group.locator(".petasos-events-nested .petasos-event")
            first_id = nested.first.get_attribute("id").removeprefix("petasos-event-")
            second_id = nested.nth(1).get_attribute("id").removeprefix("petasos-event-")
            nested.first.click()
            group.get_by_role("button", name=re.compile("^Hide the")).click()
            report["collapsed"] = group.locator(".petasos-events-nested").count() == 0
            report["details_kept"] = page.locator(".petasos-detail").count() > 0
            page.get_by_role("button", name="Refresh now").click()
            page.wait_for_timeout(300)
            report["still_collapsed"] = group.locator(".petasos-events-nested").count() == 0
            page.evaluate(
                "id => { window.location.hash = 'activity?range=all&event=' + id; }", second_id
            )
            page.wait_for_timeout(300)
            report["new_selection_expanded"] = group.locator(".petasos-events-nested").count() == 1
            # Back to the event that was hidden: the earlier Hide is not remembered.
            page.evaluate(
                "id => { window.location.hash = 'activity?range=all&event=' + id; }", first_id
            )
            page.wait_for_timeout(300)
            report["returning_selection_expanded"] = (
                group.locator(".petasos-events-nested").count() == 1
            )
        elif case == "epoch_range":
            reads: list[str] = []
            page.on(
                "request", lambda req: reads.append(req.url) if "/activity?" in req.url else None
            )
            params = "?" + "&".join(
                key + "=" + quote(value)
                for key, value in {
                    "range": "custom",
                    "from": request["from"],
                    "to": request["to"],
                }.items()
            )
            _open(page, base, "activity", params)
            _settle(page, 50)
            report["backwards"] = (
                page.get_by_text("The time range ends before it starts", exact=True).count() > 0
            )
            report["reads"] = reads
        elif case == "nullable_save":
            reset = page.request.delete(
                base + "/api/plugins/petasos/overrides/frequency.weights",
                headers={"X-Hermes-Session-Token": TOKEN},
            )
            assert reset.ok, reset.text()

            def lost_nullable_answer(route: Any) -> None:
                if route.request.method != "PUT":
                    route.continue_()
                    return
                report["sent"] = route.request.post_data_json
                if request["saved"]:
                    response = route.fetch()
                    assert response.ok, response.text()
                route.fulfill(status=503, json={"detail": "Lost answer"})

            page.route(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), lost_nullable_answer)
            candidate = {"overrides": {"frequency": {"weights": None}}}
            _open(page, base, "tryit", "?settings=" + quote(json.dumps(candidate)))
            page.get_by_role("button", name=_named("Copy to Settings")).click()
            page.get_by_role("button", name=_named("Save")).click()
            page.wait_for_function(
                "() => !document.querySelector('.petasos [data-petasos-state=saving]')"
            )
            page.wait_for_timeout(300)
            report["confirmed"] = page.locator(".petasos-saved").count() > 0
            report["draft_kept"] = (
                page.get_by_role("button", name=re.compile("^Discard all")).count() > 0
            )
            report["not_saved"] = (
                "not there when read back" in page.locator(".petasos").inner_text()
            )
        elif case == "render_failure":

            def broken_events(route: Any) -> None:
                response = route.fetch()
                body = response.json()
                body["events"] = {"unexpected": "object"}
                route.fulfill(response=response, json=body)

            pattern = re.compile(r"/api/plugins/petasos/activity\?")
            page.route(pattern, broken_events)
            page.evaluate("() => { window.location.hash = 'activity?range=all'; }")
            page.wait_for_timeout(500)
            report["message"] = page.locator("body").inner_text()
            sessions = page.get_by_role("link", name="Sessions", exact=True)
            report["host_navigation"] = sessions.is_visible()
            page.unroute(pattern, broken_events)
            reload_tab = page.get_by_role("button", name="Reload Petasos tab", exact=True)
            report["reload"] = reload_tab.count() == 1
            if report["reload"]:
                reload_tab.click()
                page.locator(".petasos-view").wait_for()
                report["recovered"] = (
                    page.get_by_role("tab", name="Activity", exact=True).count() > 0
                )
                sessions.click()
                page.wait_for_url("**/sessions")
                report["host_navigation_works"] = True
        elif case == "unknown_signing":

            def unknown_secret_status(route: Any) -> None:
                response = route.fetch()
                body = response.json()
                body["secrets"] = {"session_secret": "unknown", "hash_key": "unknown"}
                route.fulfill(response=response, json=body)

            def unknown_integrity(route: Any) -> None:
                response = route.fetch()
                body = response.json()
                integrity = {
                    "mode": "off",
                    "label": "Signature status is not known",
                    "reason": "The secrets could not be read.",
                }
                body["integrity"] = integrity
                if body.get("summary"):
                    body["summary"]["integrity"] = integrity
                route.fulfill(response=response, json=body)

            page.route(re.compile(r"/api/plugins/petasos/status(?:\?|$)"), unknown_secret_status)
            page.route(re.compile(r"/api/plugins/petasos/activity\?"), unknown_integrity)
            page.get_by_role("button", name="Refresh now").click()
            page.wait_for_timeout(300)
            _open(page, base, "activity", "?range=all")
            notices = " ".join(page.locator(".petasos-view .petasos-notice").all_text_contents())
            report["correct"] = (
                "not known" in notices.lower()
                and "Records are not being signed" not in notices
                and "A session secret is set" not in notices
            )
        elif case == "api_refusal":
            reset = page.request.put(
                base + "/api/plugins/petasos/settings",
                headers={"X-Hermes-Session-Token": TOKEN},
                data={"enabled": True},
            )
            assert reset.ok, reset.text()
            page.get_by_role("button", name="Refresh now").click()
            page.locator(".petasos-verdict [data-petasos-state=protected]").wait_for()
            message = "The server refused this change; check the saved settings."

            def api_refusal(route: Any) -> None:
                if route.request.method == "PUT":
                    route.fulfill(
                        status=409
                        if request["code"] == "unreadable"
                        else (500 if request["code"] == "restore_failed" else 400),
                        json={
                            "error": {
                                "code": request["code"],
                                "message": message,
                                "path": "enabled",
                            }
                        },
                    )
                else:
                    route.continue_()

            page.route(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), api_refusal)
            page.get_by_role("button", name=_named("Pause protection")).click()
            page.get_by_role("alertdialog").get_by_role("button", name=_named("Pause")).click()
            page.wait_for_timeout(300)
            report["shown"] = any(
                message in text
                for text in page.locator(".petasos > .petasos-notice").all_text_contents()
            )
            report["saved"] = page.locator('[data-petasos-state="saved"]').count() > 0
            report["state"] = page.locator(
                ".petasos-verdict [data-petasos-state]"
            ).first.get_attribute("data-petasos-state")
        elif case in {"unknown_secrets", "unknown_status_secrets", "unreadable_settings"}:

            def unread_settings(route: Any) -> None:
                if case == "unreadable_settings":
                    route.fulfill(
                        status=409,
                        json={
                            "error": {
                                "code": "unreadable",
                                "message": "The saved settings cannot be read.",
                                "path": None,
                            }
                        },
                    )
                    return
                response = route.fetch()
                body = response.json()
                body["secrets"] = {"session_secret": "unknown", "hash_key": "unknown"}
                route.fulfill(response=response, json=body)

            endpoint = "status" if case == "unknown_status_secrets" else "settings"
            page.route(
                re.compile(r"/api/plugins/petasos/" + endpoint + r"(?:\?|$)"), unread_settings
            )
            page.get_by_role("button", name="Refresh now").click()
            if case == "unreadable_settings":
                verdict = page.locator(".petasos-verdict [data-petasos-state]").first
                unconfirmed = page.locator(".petasos-verdict [data-petasos-state=unconfirmed]")
                unconfirmed.first.wait_for()
                _settle(page, 50)
                report["correct"] = verdict.get_attribute("data-petasos-state") == "unconfirmed"
                page.unroute(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), unread_settings)
                page.get_by_role("button", name="Refresh now").click()
                page.locator(".petasos-verdict [data-petasos-state=protected]").first.wait_for()
                _settle(page, 50)
                report["recovered"] = verdict.get_attribute("data-petasos-state") == "protected"
                report["correct"] = report["correct"] and report["recovered"]
            else:
                page.wait_for_timeout(300)
                _open(page, base, "settings")
                lines = [
                    page.locator("dt")
                    .filter(has_text=_named(label))
                    .locator("xpath=following-sibling::dd[1]")
                    .inner_text()
                    for label in ["Session secret", "Hash key"]
                ]
                report["lines"] = lines
                report["correct"] = all(
                    "not known" in line.lower() and "not set" not in line.lower() for line in lines
                )
        elif case == "unknown_outcome":

            def new_outcome(route: Any) -> None:
                response = route.fetch(
                    url=re.sub(r"([?&])outcome=[^&]*&?", r"\1", route.request.url)
                )
                body = response.json()
                event = dict(
                    body["events"][0],
                    outcome={
                        "code": "outcome_unknown",
                        "label": "Outcome not known",
                        "sentence": "The action's outcome is not known.",
                    },
                )
                body["events"] = [event]
                body["next_cursor"] = None
                route.fulfill(response=response, json=body)

            page.route(re.compile(r"/api/plugins/petasos/activity\?"), new_outcome)
            _open(page, base, "activity", "?range=all&outcome=outcome_unknown")
            badge = page.locator('.petasos-event [data-petasos-state="outcome_unknown"]')
            badge.wait_for()
            report["correct"] = (
                badge.inner_text() == "Outcome not known"
                and "petasos-status-neutral" in str(badge.get_attribute("class"))
            )
            report["filter"] = page.locator("#petasos-filter-outcome").inner_text()
        elif case == "unknown_range":
            _open(page, base, "activity", "?range=unlisted")
            group = page.get_by_role("radiogroup", name="Time", exact=True)
            report["correct"] = (
                group.locator('[tabindex="0"]').count() == 1
                and group.locator('[aria-checked="true"]').count() == 1
            )
        elif case in {"disclosure_targets", "clipboard_failure"}:
            toggles = page.get_by_role("button", name="How to add it", exact=True)
            count = toggles.count()
            for _ in range(count):
                toggles.first.click()
            if case == "disclosure_targets":
                ids = page.get_by_role(
                    "button", name="Hide how to add it", exact=True
                ).evaluate_all("nodes => nodes.map(n => n.getAttribute('aria-controls'))")
                report["correct"] = (
                    len(ids) >= 2
                    and len(set(ids)) == len(ids)
                    and all(
                        page.locator("[id='" + identity + "']").count() == 1 for identity in ids
                    )
                )
            else:
                page.evaluate(
                    """() => Object.defineProperty(navigator, 'clipboard', {
                      configurable:true, value:{writeText: () => Promise.reject(
                        new Error('Clipboard denied'))}
                    })"""
                )
                page.locator(".petasos-copy").first.click()
                page.wait_for_timeout(100)
                report["correct"] = any(
                    "select" in text.lower() and "cop" in text.lower()
                    for text in page.locator('[role="status"]').all_text_contents()
                )
                report["copied"] = page.locator(".petasos-copy").first.inner_text() == "Copied"
                report["correct"] = report["correct"] and not report["copied"]
                page.evaluate("() => { navigator.clipboard.writeText = () => Promise.resolve(); }")
                page.locator(".petasos-copy").first.click()
                page.wait_for_timeout(100)
                report["success"] = page.locator(".petasos-copy").first.inner_text() == "Copied"
                report["correct"] = report["correct"] and report["success"]
        elif case == "setup_preview":
            page.locator("#petasos-choose-job-research").click()
            apply = page.get_by_role("button", name=re.compile("^Apply Research with"))
            page.wait_for_function(
                """() => [...document.querySelectorAll('.petasos-preview button')].some(
                  b => b.textContent.startsWith('Apply ') && !b.disabled)"""
            )
            _hold(page, "preview", "/settings/preview", "POST")
            changed = page.request.put(
                base + "/api/plugins/petasos/settings",
                headers={"X-Hermes-Session-Token": TOKEN},
                data={"overrides": {"fail_mode": "closed"}},
            )
            assert changed.ok, changed.text()
            page.get_by_role("button", name="Refresh now").click()
            page.wait_for_timeout(500)
            refreshed = page.evaluate("() => window.tabGates.preview.ready")
            report["correct"] = (
                refreshed
                and apply.is_disabled()
                and page.locator(".petasos-preview .petasos-when").count() == 0
            )
            if refreshed:
                _release(page, "preview")
                page.wait_for_function(
                    """() => [...document.querySelectorAll('.petasos-preview button')].some(
                  b => b.textContent.startsWith('Apply ') && !b.disabled)"""
                )
        elif case in {"superseded_status", "superseded_pending_status"}:

            def without_status(route: Any) -> None:
                response = route.fetch()
                body = response.json()
                if route.request.method == "PUT":
                    body["status"] = None
                    body["status_reason"] = "status_unavailable"
                route.fulfill(response=response, json=body)

            page.route(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), without_status)
            _hold(page, "followup", "/status")
            page.locator("#petasos-choose-job-research").click()
            page.get_by_role("button", name=re.compile("^Apply Research with")).click()
            page.wait_for_function("() => window.tabGates.followup.ready")
            if case == "superseded_pending_status":
                _hold(page, "newer", "/status")
            page.get_by_role("button", name="Refresh now").click()
            page.wait_for_timeout(300)
            _release(page, "followup")
            if case == "superseded_pending_status":
                report["pending_state"] = page.locator(
                    ".petasos-verdict [data-petasos-state]"
                ).first.get_attribute("data-petasos-state")
                _release(page, "newer")
            page.wait_for_timeout(300)
            report["correct"] = (
                page.locator(".petasos-verdict [data-petasos-state=protected]").count() > 0
            )
        elif case == "pause_trial":
            _open(page, base, "tryit", "?settings=" + quote(json.dumps({"enabled": False})))
            report["named"] = (
                "paus" in " ".join(page.locator(".petasos-trial-line").all_text_contents()).lower()
            )
            page.get_by_role("button", name=_named("Copy to Settings")).click()
            report["staged_pause"] = (
                page.locator("#petasos-basic-enabled").get_attribute("aria-checked") == "false"
            )
        elif case == "link_text":
            view = request["view"]
            supplied = "This choice guarantees every action is safe."
            params = "?rule=petasos.syntactic.injection.ignore-previous&sentence=" + quote(
                supplied
            )
            if view == "activity":
                params = "?outcome=custom-outcome&word=" + quote(supplied)
            _open(page, base, view, params)
            _settle(page, 50)
            report["unattributed"] = page.get_by_text(supplied, exact=True).all_text_contents()
            if view == "activity":
                report["unattributed"] = [
                    text
                    for text in page.locator("#petasos-filter-outcome").all_text_contents()
                    if supplied in text
                ]
        elif case == "invalid_unquiet":
            overrides = {"rules": {"suppress": ["petasos.syntactic.injection.ignore-previous"]}}
            _open(page, base, "tryit", "?settings=" + quote(json.dumps({"overrides": overrides})))
            editor = page.locator("#petasos-try-overrides")
            if not editor.is_visible():
                page.locator("#petasos-trial").get_by_role(
                    "button", name="Technical detail", exact=True
                ).click()
            editor.fill('{"unfinished input":')
            back = page.get_by_role("button", name=re.compile("^Turn .* back on$"))
            disabled = back.is_disabled()
            if not disabled:
                back.click()
            report["correct"] = disabled and editor.input_value() == '{"unfinished input":'
        elif case == "dotted_key":
            overrides = {"rules.confidence_floor": 0.8}
            _open(page, base, "tryit", "?settings=" + quote(json.dumps({"overrides": overrides})))
            report["correct"] = page.get_by_role(
                "button", name=_named("Copy to Settings")
            ).is_disabled()
            nested = {
                "rules": {
                    "severity_overrides": {
                        "petasos.syntactic.command.pipe-to-shell": "high",
                    }
                }
            }
            _open(page, base, "tryit", "?settings=" + quote(json.dumps({"overrides": nested})))
            report["nested_allowed"] = not page.get_by_role(
                "button", name=_named("Copy to Settings")
            ).is_disabled()
            report["correct"] = report["correct"] and report["nested_allowed"]
        elif case == "mapping_error":
            _open(page, base, "settings", "?path=tools.aliases")
            page.locator("#petasos-expert").click()
            group = page.locator('[aria-labelledby="petasos-field-tools-aliases-label"]')
            group.get_by_role("button", name="Add", exact=True).click()
            group.locator("input").nth(0).fill("review_tool")
            group.locator("input").nth(1).fill("terminal")
            group.get_by_role("button", name="Add", exact=True).click()
            group.locator("input").nth(2).fill("review_tool")
            page.locator(".petasos-sections").get_by_role(
                "button", name=re.compile("^Basics")
            ).click()
            page.locator(".petasos-sections").get_by_role(
                "button", name=re.compile("^Tool calls")
            ).click()
            page.wait_for_timeout(400)
            report["correct"] = not page.get_by_role("button", name=_named("Save")).is_disabled()
        elif case == "fragment":
            page.evaluate(
                "() => { window.location.hash = 'activity?q=%&range=all&%ZZ=ignored&q=notes'; }"
            )
            page.wait_for_timeout(100)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            report["mounted"] = page.locator(".petasos-view").count() > 0
            report["search"] = (
                page.get_by_role("searchbox", name="Search activity").input_value()
                if report["mounted"]
                else None
            )
            report["all_selected"] = (
                page.get_by_role("radio", name="All", exact=True).get_attribute("aria-checked")
                == "true"
                if report["mounted"]
                else False
            )
        elif case == "comparison":
            params = "?example=notes&settings=" + quote(
                json.dumps(
                    {
                        "enabled": False,
                        "overrides": {
                            "rules": {
                                "injection_floor_scope": "inbound",
                                "suppress": ["petasos.syntactic.injection.ignore-previous"],
                            }
                        },
                    }
                )
            )
            _open(page, base, "tryit", params)
            page.locator(".petasos-compare").wait_for()
            _settle(page, 50)
            page.locator(".petasos-compare").screenshot(
                path=str(request["out"]) + "/comparison.png"
            )
            report["capture"] = str(request["out"]) + "/comparison.png"
            report["different"] = (
                page.locator(".petasos-compare .petasos-decision-text").count() == 2
            )
            report["overlaps"] = page.locator(
                ".petasos-compare-cell"
            ).evaluate_all("""cells => cells.flatMap(cell => {
              const children = [...cell.children].map(n => ({
                text:n.textContent, box:n.getBoundingClientRect()}));
              return children.flatMap((a, i) => children.slice(i + 1).filter(b =>
                Math.min(a.box.bottom,b.box.bottom) - Math.max(a.box.top,b.box.top) > 1
              ).map(b => [a.text,b.text]));
            })""")
        elif case == "signatures":

            def mixed_signatures(route: Any) -> None:
                response = route.fetch()
                body = response.json()
                first = body["events"][0]
                body["events"] = [
                    dict(first, scan_id="signature-" + str(i), integrity={"status": status})
                    for i, status in enumerate(["verified", "failed", "verified"])
                ]
                body["next_cursor"] = None
                route.fulfill(response=response, json=body)

            page.route(re.compile(r"/api/plugins/petasos/activity\?"), mixed_signatures)
            _open(page, base, "activity", "?range=all")
            page.locator(".petasos-event").first.wait_for()
            report["rows"] = page.locator(".petasos-event").count()
            report["failed_visible"] = (
                page.get_by_role("button", name=re.compile("signature does not match")).count() > 0
            )
        elif case == "pending_refresh":
            _hold(page, "write", "/settings", "PUT", '503: {"detail":"Lost answer"}', before=True)
            _hold(page, "catalog", "/settings")
            page.get_by_role("button", name=_named("Pause protection")).click()
            page.get_by_role("alertdialog").get_by_role("button", name=_named("Pause")).click()
            page.wait_for_function("() => window.tabGates.write.ready")
            page.get_by_role("button", name="Refresh now").click()
            page.wait_for_function("() => window.tabGates.catalog.ready")

            def fail_readback(route: Any) -> None:
                if route.request.method == "GET":
                    route.fulfill(status=503, json={"detail": "Readback unavailable"})
                else:
                    route.continue_()

            page.route(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), fail_readback)
            _release(page, "write")
            page.locator(".petasos-verdict [data-petasos-state=unconfirmed]").wait_for()
            _release(page, "catalog")
            report["state"] = page.locator(".petasos-verdict [data-petasos-state]").get_attribute(
                "data-petasos-state"
            )
            page.unroute(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), fail_readback)
            page.get_by_role("button", name="Refresh now").click()
            page.locator(".petasos-verdict [data-petasos-state=paused]").wait_for()
            report["recovered"] = "paused"
        elif case == "examples":
            _hold(
                page,
                "examples",
                "/playground/examples",
                error='503: {"detail":"Examples unavailable"}'
                if request["input"] == "retry"
                else None,
            )
            checks: list[Any] = []
            page.on(
                "request",
                lambda req: (
                    checks.append(req.post_data_json)
                    if req.url.split("?", 1)[0].endswith("/playground")
                    else None
                ),
            )
            params = (
                "?rule=petasos.syntactic.injection.ignore-previous"
                if request["input"] == "rule"
                else ""
            )
            _open(page, base, "tryit", params)
            if request["input"] == "retry":
                _release(page, "examples")
                page.get_by_role("button", name="Try again", exact=True).wait_for()
            kind = request["input"]
            if kind != "tool":
                page.locator("#petasos-try-text").fill("The person's own meeting notes.")
                locator = page.locator("#petasos-try-text")
            else:
                page.get_by_role("radio", name="Calls a tool", exact=True).click()
                page.locator("#petasos-try-tool").fill("terminal")
                page.locator("#petasos-try-args").fill('{"command":"echo own-input"}')
                locator = page.locator("#petasos-try-args")
            original = locator.input_value()
            if kind == "check":
                page.get_by_role("button", name=_named("Check")).first.click()
                page.wait_for_timeout(300)
            report["checks_before"] = checks.copy()
            if kind == "retry":
                page.get_by_role("button", name="Try again", exact=True).click()
            else:
                _release(page, "examples")
            page.wait_for_timeout(300)
            report["checks_after"] = checks.copy()
            report["retained"] = locator.count() > 0 and locator.input_value() == original
        elif case.startswith("page_"):
            readings: list[dict[str, Any]] = []

            def small_page(route: Any) -> None:
                url = re.sub(r"([?&])limit=\d+", r"\g<1>limit=2", route.request.url)
                response = route.fetch(url=url)
                body = response.json()
                for event in body["events"]:
                    event["summary"] += " " + event["scan_id"]
                readings.append(body)
                route.fulfill(response=response, json=body)

            page.route(re.compile(r"/api/plugins/petasos/activity\?"), small_page)
            _open(page, base, "activity", "?range=all")
            page.locator(".petasos-event").first.wait_for()
            page.evaluate(_FETCH_GATES)
            if case.startswith("page_reload"):
                # Keep the actual older answer pending while a new reading begins.
                page.evaluate("() => window.holdTabRead('older', '/activity?')")
            page.get_by_role("button", name=_named("Show older events")).click()
            if case.startswith("page_reload"):
                page.wait_for_function("() => window.tabGates.older.ready")
                if case == "page_reload_before_newest":
                    _hold(page, "newest", "/activity?")
                page.get_by_role("button", name=_named("Reload from the newest")).click()
                page.wait_for_timeout(300)
                _release(page, "older")
                if case == "page_reload_before_newest":
                    _release(page, "newest")
            else:
                page.get_by_role("button", name=_named("Reload from the newest")).wait_for()
                _open(page, base, "activity", "?range=all&q=absent-page-search")
                _open(page, base, "activity", "?range=all")
            _settle(page, 50)
            report["events"] = page.locator(".petasos-event").evaluate_all(
                "nodes => nodes.map(n => n.id)"
            )
            first = next(body for body in reversed(readings) if body.get("summary") is not None)
            report["first_page"] = [
                "petasos-event-" + event["scan_id"] for event in first["events"]
            ]
        elif case.startswith("refused_"):
            if case == "refused_resume":
                reset = page.request.put(
                    base + "/api/plugins/petasos/settings",
                    headers={"X-Hermes-Session-Token": TOKEN},
                    data={"enabled": False},
                )
                assert reset.ok, reset.text()
                page.get_by_role("button", name="Refresh now").click()
                page.locator(".petasos-verdict [data-petasos-state=paused]").wait_for()
            else:
                reset = page.request.put(
                    base + "/api/plugins/petasos/settings",
                    headers={"X-Hermes-Session-Token": TOKEN},
                    data={"enabled": True},
                )
                assert reset.ok, reset.text()
                page.get_by_role("button", name="Refresh now").click()
                page.locator(".petasos-verdict [data-petasos-state=protected]").wait_for()
            refusal = "This change cannot be saved until the unavailable check is turned off."

            def refuse(route: Any) -> None:
                if route.request.method == "PUT":
                    route.fulfill(
                        status=400,
                        json={
                            "error": {
                                "code": "invalid_settings",
                                "message": refusal,
                                "path": "scanners.semgrep.enabled",
                            }
                        },
                    )
                elif case == "refused_keep":
                    response = route.fetch()
                    body = response.json()
                    body["chosen"] = []
                    route.fulfill(response=response, json=body)
                else:
                    route.continue_()

            page.route(re.compile(r"/api/plugins/petasos/settings(?:\?|$)"), refuse)
            if case == "refused_keep":
                page.get_by_role("button", name="Refresh now").click()
                page.wait_for_timeout(200)
            if case == "refused_pause":
                page.get_by_role("button", name=_named("Pause protection")).click()
                page.get_by_role("alertdialog").get_by_role("button", name=_named("Pause")).click()
            elif case == "refused_resume":
                page.get_by_role("button", name=_named("Resume protection")).click()
            else:
                page.get_by_role("button", name=re.compile(r"^Keep .+ and .+")).click()
            page.wait_for_timeout(500)
            report["shown"] = any(
                refusal in text
                for text in page.locator(".petasos > .petasos-notice").all_text_contents()
            )
        elif case == "trial_keys":
            key = request["key"]
            overrides = {"rules": {key: {"trialMarker": "changed", "enabled": False}}}
            params = "?settings=" + quote(json.dumps({"overrides": overrides}))
            _open(page, base, "tryit", params)
            _settle(page, 50)
            copy = page.get_by_role("button", name=_named("Copy to Settings"))
            report["linked_disabled"] = copy.is_disabled()
            if not report["linked_disabled"]:
                copy.click()
                _settle(page, 50)
            report["polluted"] = page.evaluate("() => ({}).trialMarker === 'changed'")
            # By Hermes 1.0.7 this also signs the browser tab out.
            page.evaluate("() => window.sessionStorage.clear()")
            _enter(page, base)
            _open(page, base, "overview")
            _open(page, base, "tryit", "?settings=" + quote(json.dumps({"role": "coding"})))
            editor = page.locator("#petasos-try-overrides")
            if not editor.is_visible():
                page.locator("#petasos-trial").get_by_role(
                    "button", name="Technical detail", exact=True
                ).click()
            editor.fill(json.dumps(overrides))
            report["typed_disabled"] = copy.is_disabled()
            report["problem"] = page.locator("#petasos-try-overrides-error").all_text_contents()
        browser.close()
    return report


_FETCH_GATES = """() => {
  const sdk = window.__HERMES_PLUGIN_SDK__;
  const fetch = sdk.fetchJSON;
  window.tabGates = {};
  window.holdTabRead = (id, path, method = 'GET', error = null, before = false) => {
    let release;
    const wait = new Promise(resolve => { release = resolve; });
    window.tabGates[id] = {
      path, method, error, before, wait, release, claimed: false, ready: false};
  };
  sdk.fetchJSON = async (path, options = {}) => {
    const gate = Object.values(window.tabGates).find(g => !g.claimed &&
      path.replace('/api/plugins/petasos', '').startsWith(g.path) &&
      (options.method || 'GET') === g.method);
    if (gate) {
      gate.claimed = true;
      if (gate.before) { gate.ready = true; await gate.wait; }
    }
    let result, failure;
    try { result = await fetch(path, options); } catch (error) { failure = error; }
    if (gate && !gate.before) {
      gate.ready = true;
      await gate.wait;
    }
    if (gate && gate.error) throw new Error(gate.error);
    if (failure) throw failure;
    return result;
  };
}"""


def _hold(
    page: Any,
    identity: str,
    path: str,
    method: str = "GET",
    error: str | None = None,
    *,
    before: bool = False,
) -> None:
    page.evaluate("a => window.holdTabRead(...a)", [identity, path, method, error, before])


def _release(page: Any, identity: str) -> None:
    page.wait_for_function("id => window.tabGates[id].ready", arg=identity)
    page.evaluate("id => window.tabGates[id].release()", identity)
    page.wait_for_timeout(100)
