"""Say why code written for Petasos 0.5 cannot run, and what to do about it.

This module was removed in 0.6. The Hermes plugin people copied from 0.5
imports it first, and accepts any later petasos, so Hermes can give it this
one. Hermes then logs the failed import, still lists the plugin as enabled,
and runs the agent unchecked. The import still fails here, with the way out.
"""

import sys

import petasos

_MESSAGE = (
    f"petasos {petasos.__version__} cannot run code written for Petasos 0.5. "
    "If this is the Petasos plugin in Hermes, nothing is checking tool calls. "
    "Run hermes plugins install "
    "https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos "
    "--enable --yes-deps --force and restart Hermes."
)
if "hermes_cli" in sys.modules:
    # Hermes keeps a plugin's import error in its log, where nobody looks.
    print(_MESSAGE, file=sys.stderr)
raise ModuleNotFoundError(_MESSAGE, name=__name__)
