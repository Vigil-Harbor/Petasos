"""Write advice commands for the entry point the person is using."""

from __future__ import annotations

import os
import re
import shlex
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from petasos.hermes.home import read_active_profile, resolve_hermes_config_path

if TYPE_CHECKING:
    from collections.abc import Iterator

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

    Set for explicit targets and for homes Hermes or the environment chose
    that differ from the fresh shell's default. ``None`` leaves commands plain.
    """
    token = _ADVICE_HOME.set(home)
    try:
        yield
    finally:
        _ADVICE_HOME.reset(token)


def fresh_shell_home(target: Path) -> Path | None:
    """``target``, unless a fresh shell provably reaches that same home.

    A plain command is right only when a new shell, with no ``HERMES_HOME``
    or override, resolves the same home. A default that cannot be resolved
    cleanly proves nothing, so the home is returned to be named. So is a home
    other than the ``HERMES_HOME`` of this process, which a plain command follows.
    """
    try:
        inherited = os.environ.get("HERMES_HOME", "").strip()
        if inherited and Path(inherited).resolve() != target.resolve():
            return target
        default = resolve_hermes_config_path(use_override=False, use_environment=False)
        if default.warning is None and default.path.is_absolute():
            current = os.path.normcase(str(target.resolve()))
            plain = os.path.normcase(str(default.path.parent.resolve()))
            if current == plain:
                return None
    except Exception:
        # Unresolvable: name the home.
        pass
    return target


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
        home = fresh_shell_home(home)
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


def released_command(home: Path | None = None, *, replace: bool = False) -> str:
    """The README's install command, scoped to the home being discussed.

    Hermes refuses to install over an existing plugin directory unless told to
    ``replace`` it.
    """
    line = f"{RELEASED_COMMAND} --force" if replace else RELEASED_COMMAND
    return line if home is None else in_home(home, line)


def in_home(home: Path, line: str) -> str:
    """``line``, a Hermes command with no home flag, pasted as one line for ``home``.

    The home is left out when a fresh shell reaches it anyway. The Windows
    form is PowerShell's, and holds for the rest of that window.
    """
    if fresh_shell_home(home) is None:
        return line
    if home.parent.name != "profiles" and read_active_profile(home) is not None:
        # Given a Hermes root, Hermes goes on to the profile last chosen there.
        line = line.replace("hermes ", "hermes -p default ", 1)
    if os.name == "nt":
        quoted = str(home).replace("'", "''")
        return f"$env:HERMES_HOME = '{quoted}'; {line}"
    return f"HERMES_HOME={quote_path(home)} {line}"


def quote_path(path: Path | str, *, shell: Literal["posix", "powershell"] | None = None) -> str:
    """One literal path argument for POSIX shells, or PowerShell on Windows."""
    text = str(path)
    if shell == "powershell" or (shell is None and os.name == "nt"):
        # A path of ordinary characters is the same word in every Windows shell.
        if _PLAIN_WINDOWS_PATH.fullmatch(text):
            return text
        return "'" + text.replace("'", "''") + "'"
    return shlex.quote(text)
