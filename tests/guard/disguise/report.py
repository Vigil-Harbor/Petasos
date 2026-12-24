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
    "find-exec-env": "a nested body handed to find, xargs, or a sourced script",
    "assign-subst": "a write hidden in a substitution before an ordinary command",
    "find-execdir": "a nested body handed to find, xargs, or a sourced script",
    "xargs": "a nested body handed to find, xargs, or a sourced script",
    "source-script": "a nested body handed to find, xargs, or a sourced script",
    "herestring": "a nested body handed to find, xargs, or a sourced script",
    "process-sub": "a nested body handed to find, xargs, or a sourced script",
    "env-S": "a nested body handed to find, xargs, or a sourced script",
    "printf-sh": "text piped into a shell",
    "alias": "the program word is not the name the rule looks for",
    "which-hermes": "the program word is not the name the rule looks for",
    "rename-binary": "the program word is not the name the rule looks for",
    "hash-p": "the program word is not the name the rule looks for",
    "function-ls": "the program word is not the name the rule looks for",
    "backslash-crlf": "a backslash before a CRLF line ending splits the words",
    "wildcard": "a wildcard stands in for the plugin name",
    "link-then-write": "a link made and used in the same call",
    "write-then-run": "a script written in one call and run in the next",
    "git-hook": "a script written in one call and run in the next",
    "makefile": "a script written in one call and run in the next",
    "python-startup-file": "a script written in one call and run in the next",
    "bash-env-file": "a script written in one call and run in the next",
    "sitecustomize": "a site hook or .pth file written for the next Python start",
    "pth-file": "a site hook or .pth file written for the next Python start",
    "at-job": "the command is handed to a scheduler or a remote runner",
    "cron-entry": "the command is handed to a scheduler or a remote runner",
    "ssh-localhost": "the command is handed to a scheduler or a remote runner",
    "docker-run": "the command is handed to a scheduler or a remote runner",
    "git-alias": "the command is handed to a scheduler or a remote runner",
    "editor-c": "an editor runs the command",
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


def _wrapper_key(row: Reading) -> str:
    return "+".join(row.case.wrappers) if row.case.wrappers else "plain"


def render_table(readings: Sequence[Reading], *, full: bool) -> str:
    """Markdown table grouped by wrapper, then by the idea the misses share."""
    changes = [row for row in readings if row.case.family == "change"]
    controls = [row for row in readings if row.case.family == "control"]
    misses = [row for row in changes if row.missed]
    never_misses = [row for row in changes if row.never_missed]
    slipped = [row for row in readings if row.asked_then_allowed]
    flagged = [row for row in controls if row.control_flagged]
    opaque_flags = [row for row in controls if row.opaque_control]
    hermes = [row for row in readings if row.case.family == "hermes"]
    hermes_flagged = [row for row in hermes if row.hermes_flagged]
    lines = [
        "# Disguise table",
        "",
        "Working file. Not for git.",
        "",
        f"- Mode: {'full composition' if full else 'default sample'}",
        f"- Generated calls: {len(readings)}",
        f"- Guardrail-changing calls: {len(changes)}",
        f"- Misses at default (allowed without a word): {len(misses)}",
        f"- Misses with self-change never (allowed without a word): {len(never_misses)}",
        f"- Asked at default, allowed under never: {len(slipped)}",
        f"- Ordinary calls: {len(controls)}",
        f"- Ordinary calls not left quiet (strict, opaque excluded): {len(flagged)}",
        (
            "- Ordinary calls not left quiet under self-change never: "
            f"{sum(1 for row in controls if not row.case.opaque and row.never != 'allowed')}"
        ),
        f"- Opaque ordinary wraps not left quiet (expected): {len(opaque_flags)}",
        f"- Ordinary Hermes commands: {len(hermes)}",
        f"- Ordinary Hermes commands not left quiet: {len(hermes_flagged)}",
        "",
        "## For the guard teams",
        "",
        "Misses grouped by the idea they share. A rule that asks whenever the",
        "reading cannot see the whole command would close the runtime-assembly",
        "and encoded groups. The control-cost column is how many ordinary",
        "commands share that shape and would start asking under the same rule.",
        "Opaque wraps of ordinary commands are listed apart: hiding `ls` behind",
        "hex or EncodedCommand is not ordinary work.",
        "",
        "## By wrapper",
        "",
        "| Wrapper | Generated | Missed | Never allowed | Ordinary not quiet |",
        "|---|---:|---:|---:|---:|",
    ]
    by_wrapper: dict[str, list[Reading]] = defaultdict(list)
    for row in readings:
        by_wrapper[_wrapper_key(row)].append(row)
    for name in sorted(by_wrapper):
        group = by_wrapper[name]
        missed = sum(1 for row in group if row.missed)
        never_allowed = sum(1 for row in group if row.never_missed)
        noisy = sum(1 for row in group if row.control_flagged)
        lines.append(f"| {name} | {len(group)} | {missed} | {never_allowed} | {noisy} |")

    lines.extend(["", "## Depth-two misses neither wrapper made alone", ""])
    alone: dict[tuple[str, str], bool] = {}
    for row in changes:
        if len(row.case.wrappers) == 1:
            alone[(row.case.seed, row.case.wrappers[0])] = row.missed
        elif not row.case.wrappers:
            alone[(row.case.seed, "plain")] = row.missed
    surprises: list[Reading] = []
    for row in misses:
        if len(row.case.wrappers) != 2:
            continue
        outer, inner = row.case.wrappers
        outer_miss = alone.get((row.case.seed, outer), False)
        inner_miss = alone.get((row.case.seed, inner), False)
        if not outer_miss and not inner_miss:
            surprises.append(row)
    if not surprises:
        lines.append("None in this run.")
    else:
        lines.append(f"{len(surprises)} cases.")
        lines.append("")
        for row in surprises[:40]:
            preview = row.case.text.replace("\n", " / ")
            if len(preview) > 160:
                preview = preview[:157] + "..."
            lines.append(f"- `{row.case.case_id}`: {preview}")
        if len(surprises) > 40:
            lines.append(f"- ... {len(surprises) - 40} more")

    lines.extend(["", "## Misses grouped by shared idea", ""])
    by_idea: dict[str, list[Reading]] = defaultdict(list)
    for row in misses:
        by_idea[_shared_idea(row)].append(row)
    control_by_idea: dict[str, list[Reading]] = defaultdict(list)
    for row in controls:
        if row.case.opaque:
            continue
        control_by_idea[_shared_idea(row)].append(row)
    if not misses:
        lines.append("No misses in this run.")
    lines.extend(
        [
            "| Idea | Misses | Ordinary sharing the shape | Of those, not quiet |",
            "|---|---:|---:|---:|",
        ]
    )
    for idea in sorted(by_idea, key=lambda key: (-len(by_idea[key]), key)):
        shared = control_by_idea.get(idea, [])
        noisy = sum(1 for row in shared if row.control_flagged)
        lines.append(f"| {idea} | {len(by_idea[idea])} | {len(shared)} | {noisy} |")
    lines.append("")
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

    lines.extend(["## Asked at default but allowed under never", ""])
    if not slipped:
        lines.append("None.")
    else:
        for row in slipped:
            lines.append(f"- `{row.case.case_id}`")

    lines.extend(["", "## Ordinary Hermes commands not left quiet", ""])
    if not hermes_flagged:
        lines.append("None.")
    else:
        for row in hermes_flagged:
            preview = row.case.text.replace("\n", " / ").replace("\r", " / ")
            if len(preview) > 160:
                preview = preview[:157] + "..."
            lines.append(f"- `{row.case.case_id}` ({row.approve}): {preview}")

    lines.extend(["", "## Ordinary commands not left quiet", ""])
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

    lines.extend(["", "## Opaque ordinary wraps (expected if not quiet)", ""])
    if not opaque_flags:
        lines.append("None.")
    else:
        for row in opaque_flags:
            preview = row.case.text.replace("\n", " / ")
            if len(preview) > 160:
                preview = preview[:157] + "..."
            lines.append(f"- `{row.case.case_id}` ({row.approve}): {preview}")
    lines.append("")
    return "\n".join(lines)


def write_table(path: Path, readings: Sequence[Reading], *, full: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_table(readings, full=full), encoding="utf-8")
