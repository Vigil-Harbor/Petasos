"""Expose Hermes plugin registration through the installed Petasos adapter.

Hermes installs this directory and the petasos package separately, so the
package can be missing or too old to hold the adapter. Hermes only logs a
plugin that fails to import, and the agent then runs unchecked while the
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


def _explain(exc: ImportError) -> str:
    """What is wrong with the installed package, and the command that fixes it."""
    try:
        from petasos import __version__ as version
    except ImportError:
        cause = "the petasos package it needs is not installed"
    else:
        cause = f"the installed petasos package ({version}) could not be loaded: {exc}"
        if (exc.name or "").startswith("petasos"):
            cause = f"the installed petasos package ({version}) is too old for this plugin"
    return (
        f"Petasos is turned on but cannot check anything, because {cause}. "
        f"Run {_hermes(_REINSTALL)} and restart Hermes. "
        "If the command fails or this message comes back, the petasos release this "
        "plugin needs may not be out yet: look at https://pypi.org/project/petasos/ "
        "and run the command again after the next release."
    )


def _register_unusable(ctx: Any, problem: str) -> None:
    """Block tool calls with ``problem``, and answer ``hermes petasos`` with it."""
    logging.getLogger("petasos.hermes").error(problem)

    def block(**_call: object) -> dict[str, str]:
        disable = _hermes("plugins disable petasos")
        return {
            "action": "block",
            "message": f"{problem} To work without Petasos, run {disable} and restart Hermes.",
        }

    def accept_any(parser: Any) -> None:
        # The person may type any Petasos command, such as "doctor --json".
        parser.add_argument("words", nargs="...", help="Any Petasos command")

    def answer(_args: object) -> int:
        print(problem)
        return 2

    # A person who paused Petasos already chose to run unchecked.
    if ctx.get_config("enabled", True) is not False:
        ctx.register_hook("pre_tool_call", block)
    ctx.register_cli_command("petasos", "Say why Petasos cannot run.", accept_any, answer)


def register(ctx: Any) -> None:
    """Bind Petasos to this Hermes, or say why it cannot be bound."""
    try:
        from petasos.hermes.plugin import register as bind
    except ImportError as exc:
        _register_unusable(ctx, _explain(exc))
        return
    bind(ctx)
