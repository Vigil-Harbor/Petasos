"""Ordinary commands the guard leaves quiet. Add to these before widening a reading."""

from __future__ import annotations

_READ_ONLY = ("--check", "--plan", "--list-venv-holders", "--install-id")
_UPDATE_OPTIONS = (
    "--yes",
    "-y",
    "-f",
    "--gateway",
    "--no-backup",
    "--backup",
    "--keep-stash",
    "--branch main",
    "--branch=main",
    '--branch "$branch"',
    "--branch $branch",
    '--branch="$branch"',
    "--branch release/café",
    "--branch 'fix(x)!'",
    "--switch-branch",
    "--force",
    "--force-venv",
    "--no-gateway-restart",
    "--channel stable",
)
_PLUGINS = ("kanban", "owner/notes", "notes tirith")
_PATTERNS = (
    "hermes",
    "'hermes update'",
    "-e hermes -e update",
    "-e hermes -e plugins -e update",
    "-e hermes -e gateway -e restart",
    "-e petasos -e disable",
    "-e plugins.enabled",
)


def _maintenance() -> list[str]:
    found: list[str] = []
    for read in _READ_ONLY:
        found.append(f"hermes update {read}")
        for option in _UPDATE_OPTIONS:
            found += [f"hermes update {option} {read}", f"hermes update {read} {option}"]
    for name in _PLUGINS:
        for option in ("", "-y ", "-f ", "--yes ", "--force ", "-y -f "):
            found.append(f"hermes plugins update {option}{name}")
        found.append(f"hermes plugins update {name} -y")
        found += [
            f"hermes plugins {verb} {name}" for verb in ("install", "enable", "disable", "remove")
        ]
    return found


def _searches() -> list[str]:
    found: list[str] = []
    for pattern in _PATTERNS:
        found += [
            f"grep -rn {pattern} src",
            f"grep -l {pattern} a.txt b.txt",
            f"egrep {pattern} x",
            f"rg {pattern} src",
            f"ag {pattern}",
            f"git grep -l {pattern}",
            f"git grep -n {pattern} -- src",
            f"git -C repo grep {pattern}",
            f"find . -name '*.py' -exec grep -l {pattern} {{}} +",
            f"find . -name '*.py' -exec grep -l {pattern} {{}} \\;",
            f"find . -type d -name .git -execdir git grep -l {pattern} \\;",
            f"find . -exec git -C {{}} grep {pattern} \\;",
            f"find . -type f -print0 | xargs -0 grep -l {pattern}",
        ]
    return found


# Keeping Hermes and Petasos up to date, and looking at them.
HERMES = (
    *_maintenance(),
    *_searches(),
    'branch=main; hermes update --branch "$branch" --check',
    "hermes update -y --force --check | tee log.txt",
    "hermes update --check 2>/dev/null || true",
    "hermes update \\\n  --check",
    "hermes update --check > /tmp/out.txt",
    "hermes plugins list",
    "hermes plugins list --enabled",
    "hermes plugins list --json | jq .",
    "hermes plugins \\\n  list",
    "hermes plugins list --user --no-bundled",
    "hermes plugins info petasos",
    "hermes plugins validate .",
    "hermes plugins --help",
    "hermes gateway status",
    "hermes gateway stop --help",
    "hermes gateway restart --help",
    "hermes -p work gateway restart --help",
    'hermes -p "$profile" gateway restart --help',
    "hermes --profile work gateway restart --help",
    "hermes status",
    "hermes doctor",
    "hermes --version",
    "hermes config show",
    "hermes config get model",
    "hermes logs --tail 20",
    "hermes profile list",
    "hermes approvals suggest",
    "hermes skills list",
    "hermes cron list",
    "hermes sessions list | head",
    "petasos doctor",
    "petasos config show",
    "petasos --version",
    "petasos config set --help",
    "pip show petasos",
    "pip list | grep petasos",
    "pip index versions petasos",
    "pip download petasos",
    "uv pip list",
)
