"""Write advice commands for the entry point the person is using."""

from __future__ import annotations

import os
import re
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
_ADVICE_HOME: ContextVar[Path | None] = ContextVar("petasos_advice_home", default=None)
_PLAIN_WINDOWS_PATH = re.compile(r"[A-Za-z0-9_@%+=:,./\\-]+")


@contextmanager
def invocation(*, registered: bool) -> Iterator[None]:
    """Scope command advice to one CLI call or dashboard request, then restore it."""
    token = _REGISTERED.set(registered)
    try:
        yield
    finally:
        _REGISTERED.reset(token)


@contextmanager
def advice_home(home: Path | None) -> Iterator[None]:
    """Name ``home`` in every command printed inside the block.

    Set when the operator pointed a command at a home or a profile, so the
    next command it suggests acts on the same one. ``None`` leaves commands
    as they are, which is right when Hermes or the environment chose the home.
    """
    token = _ADVICE_HOME.set(home)
    try:
        yield
    finally:
        _ADVICE_HOME.reset(token)


def command(
    tail: str,
    *,
    registered: bool | None = None,
    registered_available: bool = True,
    home: Path | Literal[False] | None = None,
) -> str:
    """Format a standalone command tail, retaining its arguments unchanged.

    Library calls default to the standalone program. A caller that specifically
    needs Hermes's Python can request the registered form explicitly. If a
    change removes that command, doctor can use the Python running Petasos now.
    Install repairs instead name the published and checkout routes explicitly.
    """
    if home is None:
        home = _ADVICE_HOME.get()
    elif home is False:
        # The caller names the home another way, such as an environment variable.
        home = None
    if home is not None:
        tail += f" --home {quote_path(home)}"
    if _REGISTERED.get() if registered is None else registered:
        if not registered_available:
            if tail == "hermes install" or tail.startswith("hermes install "):
                return (
                    f"{released_command(home)} (published install) or "
                    f"petasos {tail} (from the checkout's Python environment)"
                )
            python = quote_path(sys.executable)
            # PowerShell runs a quoted path only through its call operator.
            prefix = "& " if os.name == "nt" and python.startswith("'") else ""
            return f"{prefix}{python} -m petasos {tail}"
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
        # A path of ordinary characters is the same word in every Windows shell.
        if _PLAIN_WINDOWS_PATH.fullmatch(text):
            return text
        return "'" + text.replace("'", "''") + "'"
    return shlex.quote(text)
