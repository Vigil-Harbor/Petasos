"""Expose Hermes plugin registration through the installed Petasos adapter.

Hermes installs this directory and the petasos package separately, so the
package can be missing, too old to hold the adapter, or broken. Hermes only
logs a plugin that fails to load, and the agent then runs unchecked while the
plugin list says enabled. This file says what is wrong wherever a person
looks, and blocks tool calls until it is fixed.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

__all__ = ["register"]

# The README's command, run again. "hermes plugins update" is not enough: it
# leaves the package alone when this directory is already current. Running it
# again helps only when PyPI holds the package the newest plugin asks for.
_REINSTALL = (
    "plugins install https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos "
    "--enable --yes-deps --force"
)


def _hermes(tail: str) -> str:
    """A Hermes command for the profile this plugin directory belongs to."""
    home = Path(__file__).absolute().parents[2]
    profile = f"-p {home.name} " if home.parent.name == "profiles" else ""
    return f"hermes {profile}{tail}"


def _explain(exc: Exception) -> str:
    """What is wrong with the installed package, and the command that fixes it."""
    later = (
        "If the command fails or this message comes back, the petasos release this "
        "plugin needs may not be out yet: look at https://pypi.org/project/petasos/ "
        "and run the command again after the next release."
    )
    try:
        from petasos import __version__ as version
    except ImportError:
        cause = "the petasos package it needs is not installed"
    else:
        if isinstance(exc, ImportError) and (exc.name or "").startswith("petasos"):
            cause = f"the installed petasos package ({version}) is too old for this plugin"
        else:
            cause = f"the installed petasos package ({version}) could not start: {exc}"
            later = (
                "If this message comes back, report it at "
                "https://github.com/Vigil-Harbor/Petasos/issues."
            )
    return (
        f"Petasos is turned on but cannot check anything, because {cause}. "
        f"Run {_hermes(_REINSTALL)} and restart Hermes. {later}"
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
        "Petasos is pinned on for this machine. "
        f"After that restart, {_hermes('petasos unpin')} removes the pin. "
        "To work without Petasos before that, take petasos out of plugins.enabled in "
        f"{pin}, {disable}"
    )


def _register_unusable(ctx: Any, problem: str) -> None:
    """Block tool calls with ``problem``, and answer ``hermes petasos`` with it."""
    logging.getLogger("petasos.hermes").error(problem)

    problem = f"{problem} {_without_petasos()}"

    def block(**_call: object) -> dict[str, str]:
        return {"action": "block", "message": problem}

    def accept_any(parser: Any) -> None:
        # The person may type any Petasos command, such as "doctor --json".
        parser.add_argument("words", nargs="...", help="Any Petasos command")

    def answer(_args: object) -> int:
        print(problem)
        return 2

    try:
        paused = ctx.get_config("enabled", True) is False
    except Exception:
        paused = False
    # A person who paused Petasos already chose to run unchecked.
    if not paused:
        ctx.register_hook("pre_tool_call", block)
    ctx.register_cli_command("petasos", "Say why Petasos cannot run.", accept_any, answer)


def register(ctx: Any) -> None:
    """Bind Petasos to this Hermes, or say why it cannot be bound."""
    try:
        from petasos.hermes.plugin import register as bind

        bind(ctx)
    except Exception as exc:
        # Any failure here would leave the agent running with no hook at all.
        _register_unusable(ctx, _explain(exc))
