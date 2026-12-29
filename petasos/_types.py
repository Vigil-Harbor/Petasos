"""Say why code written for Petasos 0.5 cannot run, and what to do about it.

This module was removed in 0.6. The Hermes plugin people copied from 0.5
imports it first, and accepts any later petasos, so Hermes can give it this
one. Hermes then logs the failed import, still lists the plugin as enabled,
and runs the agent unchecked. The import still fails here, with the way out.
"""

import sys
from pathlib import Path

import petasos


def _profile() -> str | None:
    """The profile of the plugin that imports this, or None when nothing says.

    Taken from where the plugin is. ``HERMES_HOME`` will not do: Hermes checks
    a plugin under a temporary one. Its plugin doctor also checks a temporary
    copy, and then only the command line says which profile was meant.
    """
    home = Path()
    frame = sys._getframe()
    while frame.f_back is not None:
        frame = frame.f_back
        entry = Path(str(frame.f_globals.get("__file__") or ""))
        if entry.parent.parent.name == "plugins":
            home = entry.parents[2]
            break
    if home.parent.name == "profiles":
        return home.name
    if home != Path() and not home.name.startswith("hermes-plugin-doctor-"):
        return "default"
    typed = getattr(sys.modules.get("hermes_cli.main"), "explicit_cli_profile", None)
    name = typed() if callable(typed) else None
    return name if isinstance(name, str) else None


_NAMED = _profile()
_MESSAGE = (
    f"petasos {petasos.__version__} cannot run code written for Petasos 0.5. "
    "If this is the Petasos plugin in Hermes, nothing is checking tool calls. "
    f"Run hermes {f'-p {_NAMED} ' if _NAMED else ''}plugins install "
    "https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos "
    "--enable --yes-deps --force and restart Hermes."
)
if "hermes_cli" in sys.modules:
    # Hermes keeps a plugin's import error in its log, where nobody looks.
    print(_MESSAGE, file=sys.stderr)
raise ModuleNotFoundError(_MESSAGE, name=__name__)
