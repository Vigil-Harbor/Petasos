"""Expose Hermes plugin registration through the installed Petasos adapter.

Hermes installs this directory and the petasos package separately, so the
package can be missing, too old to hold the adapter, or broken. Hermes only
logs a plugin that fails to load, and the agent then runs unchecked while the
plugin list says enabled. So whatever goes wrong here ends with a hook that
blocks tool calls and says why, and with a ``hermes petasos`` that says it too.
That part imports nothing from the package.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shlex
import sys
from importlib import metadata
from pathlib import Path
from typing import Any

__all__ = ["register"]

_PLUGIN = Path(__file__).absolute().parent
_HOME = _PLUGIN.parents[1]
# "hermes plugins doctor" loads a copy of this directory from a temporary home.
_COPY = _HOME.name.startswith("hermes-plugin-doctor-")
_ISSUES = "https://github.com/Vigil-Harbor/Petasos/issues"

# The README's command, run again. "hermes plugins update" is not enough: it
# leaves the package alone when this directory is already current. Running it
# again helps only when PyPI holds the package the newest plugin asks for.
_REINSTALL = (
    "plugins install https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos "
    "--enable --yes-deps --force"
)


def _profile() -> str | None:
    """The profile this plugin directory belongs to.

    For the plugin doctor's copy it is the one on the command line. With none
    there, a command that names none reaches the profile it was asked about.
    """
    if not _COPY:
        return _HOME.name if _HOME.parent.name == "profiles" else "default"
    typed = getattr(sys.modules.get("hermes_cli.main"), "explicit_cli_profile", None)
    name = typed() if callable(typed) else None
    return name if isinstance(name, str) else None


def _hermes(tail: str) -> str:
    """A Hermes command for the profile this plugin directory belongs to.

    The profile is named whenever it is known. Without it, Hermes runs the command
    for the profile the person last chose, which can be another one.
    """
    profile = _profile()
    return f"hermes -p {profile} {tail}" if profile else f"hermes {tail}"


def _cause(exc: BaseException) -> str:
    """What is wrong with the installed package."""
    try:
        version = metadata.version("petasos")
    except Exception:
        return "the petasos package it needs is not installed"
    if isinstance(exc, ImportError) and (exc.name or "").startswith("petasos"):
        return f"the installed petasos package ({version}) is too old for this plugin"
    return (
        f"the installed petasos package ({version}) could not start: {type(exc).__name__}: {exc}"
    )


def _fix(cause: str) -> tuple[str, str]:
    """The command that puts it right, and what to do if that does not help."""
    project = _PLUGIN / "pyproject.toml"
    if project.is_file() and "[tool.uv.sources]" in project.read_text(encoding="utf-8"):
        home = str(_HOME)
        quoted = "'" + home.replace("'", "''") + "'" if os.name == "nt" else shlex.quote(home)
        target = f"--home {quoted}" if not _COPY else f"--profile {_profile() or 'default'}"
        return (
            f"petasos hermes install {target}",
            "Use the Python your Petasos checkout is installed in. "
            "If it ends with one more command to run, run that before you restart. "
            f"If this message comes back, report it at {_ISSUES}.",
        )
    lost = ""
    if project.is_file() and "petasos[" in project.read_text(encoding="utf-8"):
        lost = (
            "That takes out the scanners you added. Add them again afterwards with "
            "hermes petasos scanner add. "
        )
    if "could not start" in cause:
        return _hermes(_REINSTALL), f"{lost}If this message comes back, report it at {_ISSUES}."
    return _hermes(_REINSTALL), lost + (
        "If the command fails or this message comes back, the petasos release this "
        "plugin needs may not be out yet: look at https://pypi.org/project/petasos/ "
        "and run the command again after the next release."
    )


def _pin_file() -> Path | None:
    """The machine-level file that keeps this plugin on, whatever a profile says."""
    try:
        from hermes_cli.managed_scope import get_managed_dir, load_managed_config

        if "petasos" in load_managed_config()["plugins"]["enabled"]:
            return Path(get_managed_dir()) / "config.yaml"
    except Exception:
        pass
    return None


def _without_petasos() -> str:
    """How to work without Petasos. Turning a pinned plugin off does not."""
    disable = f"run {_hermes('plugins disable petasos')} and restart Hermes."
    pin = _pin_file()
    if pin is None:
        return f"To work without Petasos, {disable}"
    return (
        "Petasos is pinned on for this machine. To work without it, take petasos out of "
        f"plugins.enabled in {pin}, {disable}"
    )


def _describe(exc: BaseException) -> tuple[str, str]:
    """The message a person reads, and the same facts for ``doctor --json``."""
    where = "this Hermes profile" if _COPY else f"the Hermes profile {_profile()} ({_HOME})"
    cause = _cause(exc)
    wrong = f"Petasos is turned on for {where} but cannot check anything, because {cause}."
    fix, later = _fix(cause)
    after = f"{later} {_without_petasos()}"
    check = {
        "id": "plugin_load",
        "status": "fail",
        "summary": wrong,
        "meaning": after,
        "next_step": fix,
        "detail": [],
    }
    report = {
        "verdict": "not_protected",
        "exit_code": 2,
        "summary": wrong,
        "home": str(_HOME),
        "checks": [check],
        "suggestions": [],
    }
    message = f"{wrong} Until that is fixed, it blocks every tool call. "
    return f"{message}Run {fix} and restart Hermes. {after}", json.dumps(report, indent=2)


def _register_unusable(ctx: Any, exc: BaseException) -> None:
    """Block tool calls and answer ``hermes petasos``, both with what is wrong."""
    try:
        problem, report = _describe(exc)
    except Exception:
        problem = (
            f"Petasos cannot start in {_HOME}, so it blocks every tool call. "
            f"To work without Petasos, run {_hermes('plugins disable petasos')} "
            "and restart Hermes."
        )
        report = json.dumps({"verdict": "not_protected", "exit_code": 2, "summary": problem})
    logging.getLogger("petasos.hermes").error("%s", problem)

    def block(**_call: object) -> dict[str, str]:
        return {"action": "block", "message": problem}

    def accept_any(parser: Any) -> None:
        # The person may type any Petasos command, such as "doctor --json".
        parser.add_argument("words", nargs="...", help="Any Petasos command")

    def answer(args: Any) -> int:
        print(report if "--json" in args.words else problem)
        return 2

    paused = False
    with contextlib.suppress(Exception):
        paused = ctx.get_config("enabled", True) is False
    # A person who paused Petasos already chose to run unchecked.
    if not paused:
        ctx.register_hook("pre_tool_call", block)
    with contextlib.suppress(Exception):
        ctx.register_cli_command("petasos", "Say why Petasos cannot run.", accept_any, answer)


def register(ctx: Any) -> None:
    """Bind Petasos to this Hermes, or say why it cannot be bound."""
    try:
        from petasos.hermes.plugin import register as bind

        bind(ctx)
    except BaseException as exc:
        # Any failure here would leave the agent running with no hook at all.
        _register_unusable(ctx, exc)
        if isinstance(exc, KeyboardInterrupt):
            raise
