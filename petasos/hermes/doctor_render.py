"""Text and JSON views of one doctor report.

Both views read the report. Neither invents a fact the other does not have.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from petasos.hermes.doctor_model import EXIT_NOT_PROTECTED
from petasos.hermes.invocation import command

if TYPE_CHECKING:
    from petasos.hermes.doctor_model import Check, Report, Status

_MARK = {"ok": "[ok]", "warn": "[~~]", "fail": "[!!]", "info": "[??]"}
_COLOUR = {"ok": "32", "warn": "33", "fail": "31", "info": "36"}


def report_payload(report: Report) -> dict[str, object]:
    """The JSON object. The text view prints the same sentences."""
    return {
        "verdict": report.verdict,
        "exit_code": report.exit_code,
        "summary": headline(report),
        "home": str(report.home),
        "home_reason": report.home_reason,
        "checks": [
            {
                "id": check.id,
                "status": check.status,
                "summary": check.summary,
                "meaning": check.meaning,
                "next_step": check.next_step,
                "detail": list(check.detail),
            }
            for check in report.checks
        ],
        "suggestions": list(report.suggestions),
        "protected_paths": list(report.protected_paths),
        "paths_summary": report.paths_summary,
        "detail": report.detail,
    }


def render_json(report: Report) -> str:
    """The report as a JSON object, including the path list."""
    return json.dumps(report_payload(report), indent=2, sort_keys=True) + "\n"


def render_text(report: Report, *, verbose: bool, color: bool) -> str:
    """The report a person reads. Colour is applied only to the marks.

    The default is the verdict, what is wrong with the command that fixes it,
    and what is in use. Every check, passed or not, and the protected-path
    list are printed only when ``verbose`` is true.
    """
    lines = [
        headline(report),
        f"Profile: {report.detail.get('profile')}",
        f"Home: {report.home} ({report.home_reason})",
    ]
    # The check lines below repeat each explanation, so verbose steps leave it out.
    lines.extend(_steps(report, explain=not verbose))
    protected = report.exit_code != EXIT_NOT_PROTECTED
    if verbose:
        lines.append("")
        lines.extend(_check_lines(report, color=color))
    elif protected:
        lines.append("")
        lines.extend(
            check.summary
            for check in report.checks
            if check.id in {"settings", "question_order"}
            or (check.id == "pin" and check.status == "ok")
        )
        lines.append(f"Checks in use: {', '.join(_running(report))}.")
    others = [
        check
        for check in report.checks
        if check.status == "info" and check.id.startswith(("other_profiles", "profile_"))
    ]
    if others and not verbose:
        # The verdict is about one profile, so a person has to know this whatever it says.
        lines.extend(("", "Other profiles"))
        for check in others:
            lines.extend((check.summary, f"Next: {check.next_step}"))
    if report.suggestions and (protected or verbose):
        lines.extend(("", "Suggestions"))
        lines.extend(f"- {suggestion}" for suggestion in report.suggestions)
    lines.append("")
    if verbose:
        lines.extend(_verbose_lines(report))
    else:
        lines.append(f"To see every check, run {command('doctor --verbose')}")
    return "\n".join(lines) + "\n"


def _steps(report: Report, *, explain: bool) -> list[str]:
    """What is wrong, worst first. Problems with one fix are one step."""
    problems = [check for check in report.checks if check.status in {"warn", "fail"}]
    if not problems:
        return []
    problems.sort(key=lambda check: check.status != "fail")
    steps: dict[str, list[Check]] = {}
    for check in problems:
        if check.next_step:
            steps.setdefault(check.next_step, []).append(check)
    lines = ["", "What to do" if steps else "What to know"]
    for number, (next_step, checks) in enumerate(steps.items(), start=1):
        first, *others = checks
        lines.append(f"{number}. {first.summary}")
        if explain:
            lines.extend(f"   {text}" for text in first.meaning.splitlines())
        lines.extend(f"   Also: {check.summary}" for check in others)
        lines.append(f"   Next: {next_step}")
    for check in problems:
        # A warning with nothing to run is still a reason for the verdict.
        if not check.next_step:
            lines.append(f"- {check.summary}")
            if explain:
                lines.extend(f"  {text}" for text in check.meaning.splitlines())
    return lines


def _running(report: Report) -> list[str]:
    rows = report.detail.get("scanners")
    if not isinstance(rows, list):
        return []
    unread = {check.id for check in report.checks if check.status == "info"}
    return [
        str(row["label"])
        + (" (its model was not checked)" if f"scanner_{row['id']}" in unread else "")
        for row in rows
        if row.get("state") == "active"
    ]


def _check_lines(report: Report, *, color: bool) -> list[str]:
    lines: list[str] = []
    if not any(report.paths_summary in check.meaning for check in report.checks):
        lines.extend((report.paths_summary, ""))
    guardrail = next((check for check in report.checks if check.id == "guardrail"), None)
    pin = next((check for check in report.checks if check.id == "pin"), None)
    repeated = (
        guardrail is not None
        and pin is not None
        and (guardrail.summary, guardrail.meaning) == (pin.summary, pin.meaning)
    )
    for check in report.checks:
        # Keep both API facts, but print the pin's status and explanation once.
        if repeated and check.id == "guardrail":
            continue
        lines.append(f"{_paint(_MARK[check.status], check.status, color=color)}  {check.summary}")
        for extra in (*check.meaning.splitlines(), *check.detail):
            lines.append(f"      {extra}")
        if check.id == "guardrail" or (repeated and check.id == "pin"):
            if report.protected_paths:
                lines.append("      Paths protected today:")
                for path in report.protected_paths:
                    lines.append(f"      - {path}")
            else:
                lines.append("      No protected paths could be listed.")
    return lines


def headline(report: Report) -> str:
    """The first line, from the verdict."""
    if report.verdict == "protected":
        return "Protected. Petasos is checking tool calls for this agent."
    if report.verdict == "protected_with_warnings":
        return (
            "Protected, with warnings. Petasos is checking tool calls, "
            "and something below needs a look."
        )
    return "Not protected. Doctor could not confirm the required protection for this agent."


def _verbose_lines(report: Report) -> list[str]:
    lines = ["Detail"]
    detail = report.detail
    for key in ("petasos_version", "python", "python_path", "hermes_version", "minimum_hermes"):
        lines.append(f"  {key}: {detail.get(key)}")
    for key in ("plugin_dir", "config_path", "env_path"):
        lines.append(f"  {key}: {detail.get(key)}")
    resolved = detail.get("resolved")
    if isinstance(resolved, list) and resolved:
        lines.append("  Resolved settings (path, value, where it came from):")
        for row in resolved:
            if not isinstance(row, dict):
                continue
            lines.append(
                "    "
                f"{row.get('path')} = {json.dumps(row.get('value'), default=str)} "
                f"({row.get('origin')})"
            )
    return lines


def _paint(mark: str, status: Status, *, color: bool) -> str:
    if not color:
        return mark
    code = _COLOUR[status]
    return f"\033[{code}m{mark}\033[0m"
