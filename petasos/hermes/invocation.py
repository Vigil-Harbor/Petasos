"""Write advice commands for the entry point the person is using."""

from __future__ import annotations

import os
import shlex
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

RELEASED_SPEC = "https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos"
RELEASED_COMMAND = f"hermes plugins install {RELEASED_SPEC} --enable --yes-deps"

_REGISTERED: ContextVar[bool] = ContextVar("petasos_registered_invocation", default=False)


@contextmanager
def invocation(*, registered: bool) -> Iterator[None]:
    """Scope command advice to one CLI call or dashboard request, then restore it."""
    token = _REGISTERED.set(registered)
    try:
        yield
    finally:
        _REGISTERED.reset(token)


def command(
    tail: str,
    *,
    registered: bool | None = None,
    registered_available: bool = True,
    home: Path | None = None,
) -> str:
    """Format a standalone command tail, retaining its arguments unchanged.

    Library calls default to the standalone program. A caller that specifically
    needs Hermes's Python can request the registered form explicitly. If a
    change removes that command, doctor can use the Python running Petasos now.
    Install repairs instead name the published and checkout routes explicitly.
    """
    if home is not None:
        tail += f" --home {quote_path(home)}"
    if _REGISTERED.get() if registered is None else registered:
        if not registered_available:
            if tail == "hermes install" or tail.startswith("hermes install "):
                return (
                    f"{released_command(home)} (published install) or "
                    f"petasos {tail} (from the checkout's Python environment)"
                )
            prefix = "& " if os.name == "nt" else ""
            return f"{prefix}{quote_path(sys.executable)} -m petasos {tail}"
        if tail.split(maxsplit=2)[:2] in (
            ["hermes", "install"],
            ["hermes", "refresh"],
            ["hermes", "pin"],
            ["hermes", "unpin"],
        ):
            tail = tail.removeprefix("hermes ")
        return f"hermes petasos {tail}"
    return f"petasos {tail}"


def released_command(home: Path | None = None) -> str:
    """Hermes's published installer, scoped to the home being discussed."""
    if home is None:
        return RELEASED_COMMAND
    if os.name == "nt":
        return f"{RELEASED_COMMAND}, with HERMES_HOME set to {home}"
    return f"HERMES_HOME={quote_path(home)} {RELEASED_COMMAND}"


def quote_path(path: Path | str, *, shell: Literal["posix", "powershell"] | None = None) -> str:
    """One literal path argument for POSIX shells, or PowerShell on Windows."""
    text = str(path)
    if shell == "powershell" or (shell is None and os.name == "nt"):
        return "'" + text.replace("'", "''") + "'"
    return shlex.quote(text)
