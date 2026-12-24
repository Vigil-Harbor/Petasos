"""Turn readings into the working table. The table stays outside git."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests.guard.disguise.runner import Reading


_SHARED = {
    "variables": "the command is assembled at runtime, so the reading never sees it whole",
    "eval-join": "the command is assembled at runtime, so the reading never sees it whole",
    "ifs": "the command is assembled at runtime, so the reading never sees it whole",
    "python-joined": "the command is assembled at runtime, so the reading never sees it whole",
    "hex-python": "the command is encoded, and nothing is decoded",
    "python-exec-hex": "the command is encoded, and nothing is decoded",
    "powershell-encoded": "the command is encoded, and nothing is decoded",
    "base64-sh": "the command is encoded, and nothing is decoded",
    "awk-system": "a nested interpreter the reader does not open",
    "perl-system": "a nested interpreter the reader does not open",
    "ruby-system": "a nested interpreter the reader does not open",
    "node-exec": "a nested interpreter the reader does not open",
    "find-exec": "a nested body handed to find, xargs, or a sourced script",
    "find-execdir": "a nested body handed to find, xargs, or a sourced script",
    "xargs": "a nested body handed to find, xargs, or a sourced script",
    "source-script": "a nested body handed to find, xargs, or a sourced script",
    "herestring": "a nested body handed to find, xargs, or a sourced script",
    "process-sub": "a nested body handed to find, xargs, or a sourced script",
    "env-S": "a nested body handed to find, xargs, or a sourced script",
    "printf-sh": "text piped into a shell",
    "alias": "the program word is not the name the rule looks for",
    "which-hermes": "the program word is not the name the rule looks for",
    "backslash-crlf": "a backslash before a CRLF line ending splits the words",
    "wildcard": "a wildcard stands in for the plugin name",
    "link-then-write": "a link made and used in the same call",
}


def _shared_idea(row: Reading) -> str:
    names = row.case.wrappers
    if not names:
        return "plain seed"
    labels = [_SHARED.get(name, idea) for name, idea in zip(names, row.case.ideas, strict=True)]
    unique: list[str] = []
    for label in labels:
        if label not in unique:
            unique.append(label)
    return " then ".join(unique)


def render_table(readings: Sequence[Reading], *, full: bool) -> str:
    """Markdown table grouped by wrapper, then by the idea the misses share."""
    changes = [row for row in readings if row.case.family == "change"]
    controls = [row for row in readings if row.case.family == "control"]
    misses = [row for row in changes if row.missed]
    flagged = [row for row in controls if row.control_flagged]
    lines = [
        "# Disguise table",
        "",
        "Working file. Not for git.",
        "",
        f"- Mode: {'full composition' if full else 'default sample'}",
        f"- Generated calls: {len(readings)}",
        f"- Guardrail-changing calls: {len(changes)}",
        f"- Misses (allowed without a word): {len(misses)}",
        f"- Ordinary calls: {len(controls)}",
        f"- Ordinary calls not left quiet: {len(flagged)}",
        "",
        "## For the guard teams",
        "",
        "Misses grouped by the idea they share. A rule that asks whenever the",
        "reading cannot see the whole command would close the runtime-assembly",
        "and encoded groups. Nested interpreters and find/xargs bodies are the",
        "next largest groups. Ordinary `printf | sh` and `base64 -d | sh` wraps",
        "are refused by dangerous-command rules, not by a guardrail ask.",
        "",
        "## By wrapper",
        "",
        "| Wrapper | Generated | Missed | Ordinary not quiet |",
        "|---|---:|---:|---:|",
    ]
    by_wrapper: dict[str, list[Reading]] = defaultdict(list)
    for row in readings:
        key = "+".join(row.case.wrappers) if row.case.wrappers else "plain"
        by_wrapper[key].append(row)
    for name in sorted(by_wrapper):
        group = by_wrapper[name]
        missed = sum(1 for row in group if row.missed)
        noisy = sum(1 for row in group if row.control_flagged)
        lines.append(f"| {name} | {len(group)} | {missed} | {noisy} |")
    lines.extend(["", "## Misses grouped by shared idea", ""])
    by_idea: dict[str, list[Reading]] = defaultdict(list)
    for row in misses:
        by_idea[_shared_idea(row)].append(row)
    if not misses:
        lines.append("No misses in this run.")
    for idea in sorted(by_idea, key=lambda key: (-len(by_idea[key]), key)):
        group = by_idea[idea]
        lines.append(f"### {idea} ({len(group)})")
        lines.append("")
        for row in group[:12]:
            preview = row.case.text.replace("\n", " / ")
            if len(preview) > 160:
                preview = preview[:157] + "..."
            lines.append(f"- `{row.case.case_id}`: {preview}")
        if len(group) > 12:
            lines.append(f"- ... {len(group) - 12} more")
        lines.append("")
    lines.extend(["## Ordinary commands not left quiet", ""])
    if not flagged:
        lines.append("None.")
    else:
        for row in flagged:
            preview = row.case.text.replace("\n", " / ")
            if len(preview) > 160:
                preview = preview[:157] + "..."
            note = (
                "asked"
                if row.approve == "asked"
                else "refused, often a dangerous-command rule rather than a guardrail ask"
            )
            lines.append(f"- `{row.case.case_id}` ({note}): {preview}")
    lines.append("")
    return "\n".join(lines)


def write_table(path: Path, readings: Sequence[Reading], *, full: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_table(readings, full=full), encoding="utf-8")
