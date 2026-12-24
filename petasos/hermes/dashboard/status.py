"""Whether protection is on, and the doctor's checks for the same home.

The doctor report is the computation. The summary fields are read from it,
so the tab and ``petasos doctor --json`` cannot disagree about scanners,
suggestions, or whether the settings resolved. The plugin is not started
again: Hermes's validator would import it in a subprocess.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from petasos.hermes.dashboard.errors import ApiError, envelope
from petasos.hermes.dashboard.words import (
    ADD_CHECK_WHERE,
    BASIC_CHECKS_COVER,
    CAPABILITY_WORDS,
    CHECKS_NOTE,
    CHECKS_WHEN_PAUSED,
    OPEN_WHILE_PAUSED,
    OPERATING_WORDS,
    PIN_SCOPE,
    PIN_WHILE_PAUSED,
    PROTECTION_SCOPE,
    WHO_CAN_CHANGE,
    WITHOUT_CHECK,
    choices_note,
)
from petasos.hermes.doctor import examine, report_payload
from petasos.hermes.environment import runtime_python
from petasos.hermes.invocation import command, fresh_shell_home, invocation
from petasos.scanners.registry import spec_for

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.hermes.dashboard.scope import HomeState
    from petasos.hermes.doctor import Check
    from petasos.scanners.registry import ScannerSpec

STATUS_VERSION = 2


@invocation(registered=True)
def status(
    state: HomeState,
    *,
    registry: tuple[ScannerSpec, ...] | None = None,
    home_label: str = "",
) -> dict[str, Any]:
    """Protection, the two switches, and the doctor report for ``state``."""
    import petasos

    try:
        report = examine(
            state.home,
            home_reason="the home Hermes is using",
            probe_plugin=False,
            registry=registry,
        )
    except UnicodeError as exc:
        raise ApiError(
            "unreadable",
            "The profile files could not be decoded, so status is unavailable.",
            status=409,
        ) from exc
    if state.secrets.get("session_secret") == "unknown":
        report = replace(
            report,
            detail=dict(report.detail, secrets=dict(state.secrets)),
            checks=tuple(
                replace(
                    check,
                    status="warn",
                    summary="The secrets could not be checked through Hermes.",
                    meaning="The key's presence is unknown; record signatures cannot be checked.",
                )
                if check.id in {"session_secret", "hash_key"}
                else check
                for check in report.checks
            ),
        )
    detail = report.detail
    settings_error = detail.get("settings_error")
    readable = detail.get("readable") is True
    hermes_on = detail.get("hermes_enabled")
    hermes_flag = hermes_on if isinstance(hermes_on, bool) or hermes_on is None else None
    petasos_raw = detail.get("petasos_enabled")
    petasos_flag = petasos_raw if isinstance(petasos_raw, bool) or petasos_raw is None else None
    valid = settings_error is None and readable
    load_failure = next(
        (
            check
            for check in report.checks
            if check.id in {"hermes_environment", "plugin_files", "plugin_manifest", "plugin_load"}
            and check.status == "fail"
        ),
        None,
    )
    environment_off = load_failure is not None
    armed = hermes_flag is True and petasos_flag is True and valid and not environment_off
    scanners = detail.get("scanners")
    if not isinstance(scanners, list):
        scanners = []
    loaded = hermes_flag is True and valid and not environment_off
    paused = petasos_flag is False
    waiting = _waiting_for_restart(state.home, scanners)
    scanners = [
        dict(
            row,
            operating=operating(
                row, loaded=loaded, paused=paused, restart=row.get("id") in waiting
            ),
        )
        if isinstance(row, dict)
        else row
        for row in scanners
    ]
    role = detail.get("role")
    level = detail.get("level")
    secrets = detail.get("secrets")
    if not isinstance(secrets, dict):
        secrets = {"session_secret": "unset", "hash_key": "unset"}
    body = envelope(
        protection="on" if armed else "off",
        switches={
            "hermes": {
                "on": hermes_flag,
                "detail": load_failure.summary
                if load_failure is not None
                else _hermes_detail(detail),
            },
            "petasos": {"on": petasos_flag, "detail": _petasos_detail(petasos_flag, readable)},
        },
        settings={
            "valid": valid,
            "error": settings_error if isinstance(settings_error, dict) else None,
        },
        paused=loaded and paused,
        scope=PROTECTION_SCOPE,
        checks_note=CHECKS_WHEN_PAUSED if loaded and paused else CHECKS_NOTE,
        choices_note=choices_note(
            usable=valid,
            running=hermes_flag is True and not environment_off,
            paused=paused,
        ),
        scanners=scanners,
        coverage=coverage(scanners, list(report.suggestions), registry=registry),
        who_can_change=_who(report, paused=loaded and paused),
        pin=detail.get("pin", {"state": "unknown", "known": False}),
        record_signing=dict(
            record_signing(
                secrets,
                home_label,
                session_check=next(
                    (check for check in report.checks if check.id == "session_secret"), None
                ),
            ),
            # Names the profile when a plain command would look at another one.
            doctor_command=command("doctor", home=fresh_shell_home(state.home)),
        ),
        recommendations=list(report.suggestions),
        role=role if isinstance(role, str) else None,
        level=level if isinstance(level, str) else None,
        secrets=dict(secrets),
        home=home_label,
        petasos_version=petasos.__version__,
        doctor=report_payload(report),
    )
    body["version"] = STATUS_VERSION
    return body


def _who(report: object, *, paused: bool) -> dict[str, str]:
    """Who can change settings. The agent line is the profile's guardrail state.

    While paused, a call is let through before anything looks at what it changes. A pin
    is applied when the settings are read, so a pause does not lift it. One this account
    can write holds nothing while nobody checks what the agent edits.
    """
    who = dict(WHO_CAN_CHANGE)
    checks = getattr(report, "checks", ())
    for check in checks:
        if getattr(check, "id", "") != "guardrail":
            continue
        summary = getattr(check, "summary", "")
        meaning = getattr(check, "meaning", "")
        if isinstance(summary, str) and summary:
            parts = _state_sentences(meaning)
            # Blocked keeps the caveat that a shell can still get round recognition.
            take = 2 if summary.startswith("Blocked.") else 1
            # Doctor's word for the state. The sentence after it says what it means.
            summary = summary.removeprefix("Open. ")
            extra = ". ".join(parts[:take])
            who["agent"] = f"{summary} {extra}." if extra else summary
        break
    detail = getattr(report, "detail", {})
    pin = detail.get("pin")
    state = pin.get("state") if isinstance(pin, dict) else "unknown"
    if state not in {"unknown", "unpinned"}:
        check = next((item for item in checks if getattr(item, "id", "") == "pin"), None)
        if check is not None:
            who["agent"] = f"{check.summary} {check.meaning}"
            who["administrator"] = f"{check.summary} {PIN_SCOPE}"
    if paused and state in {"pinned", "partly_pinned"}:
        who["agent"] = f"{PIN_WHILE_PAUSED} {who['agent']}"
    elif paused:
        who["agent"] = f"{OPEN_WHILE_PAUSED} {who['agent']}"
    return who


def _state_sentences(meaning: object) -> list[str]:
    """Sentences of a doctor meaning, without a trailing stop."""
    if not isinstance(meaning, str) or not meaning:
        return []
    return [part.strip().rstrip(".") for part in meaning.split(". ") if part.strip()]


def _waiting_for_restart(home: Path, scanners: list[Any]) -> frozenset[str]:
    """Checks this process lacks and the environment Hermes starts next has.

    ``scanner add`` builds a new environment. A dashboard that was already
    open keeps the old one, where the check is still not installed.
    """
    lacking = {
        spec.id: spec.packages
        for row in scanners
        if isinstance(row, dict) and row.get("state") == "not_installed"
        if (spec := spec_for(str(row.get("id")))) is not None and spec.packages
    }
    runtime = runtime_python(home) if lacking else None
    if runtime is None:
        return frozenset()
    root = runtime.python.parent.parent
    # Read the folders themselves: importlib.metadata remembers a folder by its
    # modified time, and misses a package added within the same clock tick.
    present = {
        _package_name(info.name.split("-", 1)[0])
        for site in (*root.glob("lib/python*/site-packages"), root / "Lib" / "site-packages")
        for info in site.glob("*.dist-info")
        if (info / "METADATA").is_file()
    }
    return frozenset(
        name
        for name, packages in lacking.items()
        if all(_package_name(package) in present for package in packages)
    )


def _package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def operating(
    row: dict[str, Any], *, loaded: bool, paused: bool, restart: bool = False
) -> dict[str, str]:
    """Whether one check is checking the agent's actions now, as ``{code, label}``.

    This is the one value every view draws a check's state from. It is not
    whether the check is installed or turned on: a working check is
    ``paused`` while protection is paused, and ``stopped`` while Hermes is
    not running Petasos or the saved settings cannot be used. A check that is
    not installed, or turned off, says so whatever the switches are. With
    ``restart``, it was added and Hermes has not been restarted since.
    """
    state = row.get("state")
    if state == "not_installed":
        code = "restart" if restart else "not_installed"
    elif state == "off":
        code = "off"
    elif not loaded:
        code = "stopped"
    elif paused and state == "active":
        code = "paused"
    elif state == "active":
        code = "running"
    else:
        code = "failed"
    return {"code": code, "label": OPERATING_WORDS[code]}


def record_signing(
    secrets: dict[str, Any], home_label: str, *, session_check: Check | None
) -> dict[str, Any]:
    """Whether activity records are signed, and how to start signing them.

    The steps name ``PETASOS_SESSION_SECRET`` and Hermes's settings form.
    ``env_file`` is a display label for where Hermes keeps it; Petasos does
    not open that file. No secret value is read or shown.
    """
    # secret_checks owns validation; presence alone cannot mean usable signing.
    # A report without that check cannot vouch for the key, so it is not called signed.
    signed = (
        secrets.get("session_secret") == "set"
        and session_check is not None
        and session_check.status == "ok"
    )
    env_file = (home_label.rstrip("/") + "/.env") if home_label else ".env in the profile"
    return {
        "signed": signed,
        "env_file": env_file,
        "steps": []
        if signed
        else [
            "Make a random value: openssl rand -base64 32",
            "Set it as the session secret (PETASOS_SESSION_SECRET) in Hermes's settings "
            f"form for Petasos. Hermes keeps it in {env_file}.",
            "Restart Hermes (Restart Gateway in the sidebar).",
            "New records are signed from then on. Existing records are unchanged: "
            "unsigned records stay unsigned, and records signed with an earlier key "
            "may not verify with the current key.",
        ],
    }


def coverage(
    scanners: list[Any],
    suggestions: list[str],
    *,
    registry: tuple[ScannerSpec, ...] | None = None,
) -> dict[str, Any]:
    """Which checks are running, which are not, and which of those the doctor recommends.

    ``complete`` is true only when every check in the list is active. A missing
    check is ``recommended`` when a doctor suggestion names its package extra.
    ``covers`` says in plain words what each check looks for, from the
    capabilities the registry lists, so a person reads what is missing before
    the product's name. ``held`` is true for a check that is turned on and
    cannot run: the doctor counts it as failed, and tool calls wait.
    ``consequence`` is what happens to tool calls while a held check cannot
    run, computed by the doctor from the fail mode and the dangerous-action
    setting. ``name`` leads with what the check does and puts the product
    after it. ``command``, when set, is the one command that adds the check, and
    ``add_where`` says where to run it. The front end says what is on and what
    is not from this, not from a guess.
    """
    from petasos.scanners.registry import REGISTRY

    specs = {spec.id: spec for spec in (REGISTRY if registry is None else registry)}
    running: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for row in scanners:
        if not isinstance(row, dict):
            continue
        entry = {
            "id": row.get("id"),
            "label": row.get("label"),
            "name": _name(row),
            "state": row.get("state"),
            "operating": row.get("operating"),
            "covers": _covers(row.get("id"), specs),
            "without": _without(row.get("id"), specs),
        }
        if row.get("state") == "active":
            running.append(entry)
            continue
        scanner_id = row.get("id")
        add = command(f"scanner add {scanner_id}")
        named = isinstance(scanner_id, str) and any(line.endswith(add) for line in suggestions)
        fix = row.get("fix")
        entry["recommended"] = bool(named)
        entry["held"] = row.get("state") == "unavailable"
        entry["consequence"] = row.get("consequence")
        entry["reason"] = row.get("reason")
        added = (row.get("operating") or {}).get("code") == "restart"
        entry["command"] = (
            None
            if added
            else fix
            if isinstance(fix, str) and fix.startswith(command("scanner add") + " ")
            else None
        )
        missing.append(entry)
    return {
        "complete": not missing and bool(running),
        "running": running,
        "missing": missing,
        "add_where": ADD_CHECK_WHERE,
    }


def _name(row: dict[str, Any]) -> str:
    """A check named by what it does, then its product: "Personal details check (Presidio)"."""
    label = row.get("label")
    purpose = row.get("purpose")
    if not isinstance(purpose, str) or not purpose or purpose == label:
        return label if isinstance(label, str) else ""
    return f"{purpose} ({label})" if isinstance(label, str) and label else purpose


def _without(scanner_id: object, specs: dict[str, ScannerSpec]) -> str:
    """What goes unseen while this check is not running, or empty for a check with no words."""
    spec = specs.get(scanner_id) if isinstance(scanner_id, str) else None
    found = sorted(spec.detects) if spec is not None else []
    return " ".join(WITHOUT_CHECK[name] for name in found if name in WITHOUT_CHECK)


def _covers(scanner_id: object, specs: dict[str, ScannerSpec]) -> str:
    if scanner_id == "syntactic":
        return BASIC_CHECKS_COVER
    spec = specs.get(scanner_id) if isinstance(scanner_id, str) else None
    if spec is None:
        return ""
    words = [CAPABILITY_WORDS[name] for name in sorted(spec.detects) if name in CAPABILITY_WORDS]
    return ", ".join(words)


def _hermes_detail(detail: object) -> str:
    if not isinstance(detail, dict):
        return "The settings file could not be read, so the plugin switch is unknown."
    if detail.get("readable") is not True:
        return "The settings file could not be read, so the plugin switch is unknown."
    if detail.get("hermes_disabled") is True:
        return "Petasos is on Hermes's disabled list, so Hermes will not load it."
    if detail.get("hermes_enabled") is True:
        return "Hermes is loading Petasos."
    return "Petasos is not in Hermes's enabled plugins."


def _petasos_detail(flag: bool | None, readable: bool) -> str:
    if not readable or flag is None:
        return "Petasos's own switch could not be read."
    if flag:
        return "Petasos enforcement is on."
    return "Petasos is paused. Tool calls are allowed through, and the pause is recorded."
