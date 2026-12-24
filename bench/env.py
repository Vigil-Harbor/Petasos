"""Drop inherited HERMES_* variables so a bench run measures default settings."""

from __future__ import annotations

import os


def drop_hermes_variables() -> tuple[str, ...]:
    """Remove every HERMES_* variable and return the names that were set.

    Values are never returned or printed. A machine with Hermes installed can
    export HERMES_HOME to every shell; that home is not part of this bench.
    """
    names = tuple(sorted(key for key in os.environ if key.upper().startswith("HERMES_")))
    for name in names:
        del os.environ[name]
    return names


def hermes_env_record(dropped: tuple[str, ...]) -> str:
    """Describe the Hermes environment of this run without values."""
    if not dropped:
        return "none set"
    return "dropped before the run: " + ", ".join(dropped)
