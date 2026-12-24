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

from petasos.hermes.home import (
    hermes_root,
    profile_directories,
    read_active_profile,
    resolve_hermes_config_path,
)
from petasos.hermes.target import profile_home

if TYPE_CHECKING:
    from collections.abc import Iterator

RELEASED_SPEC = "https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos"
RELEASED_COMMAND = f"hermes plugins install {RELEASED_SPEC} --enable --yes-deps"

_REGISTERED: ContextVar[bool] = ContextVar("petasos_registered_invocation", default=False)
_ADVICE_HOME: ContextVar[Path | None] = ContextVar("petasos_advice_home", default=None)
# The home, and "hermes petasos" for it: as a plain shell needs it, and with the home named.
_STARTED_IN: ContextVar[tuple[Path, str, str] | None] = ContextVar(
    "petasos_started_in", default=None
)
_PLAIN_WINDOWS_PATH = re.compile(r"[A-Za-z0-9_@%+=:,./\\-]+")


@contextmanager
def invocation(*, registered: bool) -> Iterator[None]:
    """Scope command advice to one CLI call or dashboard request, then restore it."""
    token = _REGISTERED.set(registered)
    try:
        yield
    finally:
        _REGISTERED.reset(token)


def under_hermes() -> bool:
    """Whether this call came in as ``hermes petasos`` or from Hermes's dashboard."""
    return _REGISTERED.get()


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


@contextmanager
def started_in(home: Path) -> Iterator[None]:
    """The home Hermes started in and found ``hermes petasos`` in, for one CLI call."""
    line = "hermes petasos"
    token = _STARTED_IN.set((home, in_home(home, line), in_home(home, line, always_named=True)))
    try:
        yield
    finally:
        _STARTED_IN.reset(token)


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
        if not target.resolve().is_relative_to(hermes_root().resolve()):
            # No plain command reaches it, so this account's own home is not read.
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
    always_named: bool = False,
) -> str:
    """Format a standalone command tail, retaining its arguments unchanged.

    Library calls default to the standalone program. A caller that specifically
    needs Hermes's Python can request the registered form explicitly. If a
    change removes that command, doctor can use the Python running Petasos now.
    Install repairs instead name the published and checkout routes explicitly.

    Hermes knows ``hermes petasos`` only in a profile that has the plugin, and
    looks before it reads ``--home``. So the registered form starts Hermes in
    ``home`` itself, or in the profile that answered this call.

    ``always_named`` is for a command to run later. By then a plain command can
    reach another profile, or one where Hermes has no ``petasos`` command. So it
    names ``home`` and where Hermes starts, also where it would not have to.
    """
    if home is None:
        home = _ADVICE_HOME.get()
    elif home is False:
        # The caller names the home another way, such as an environment variable.
        home = None
    named = None if home is None else home if always_named else fresh_shell_home(home)
    with_home = tail if named is None else f"{tail} --home {quote_path(named)}"
    if under_hermes() if registered is None else registered:
        if not registered_available:
            tail = with_home
            if tail == "hermes install" or tail.startswith("hermes install "):
                return (
                    f"{released_command(named)} (published install) or "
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
        if home is None:
            return f"hermes petasos {tail}"
        started = _STARTED_IN.get()
        if started is None:
            if always_named:
                tail += f" --home {quote_path(home)}"
            return in_home(home, f"hermes petasos {tail}", always_named=always_named)
        there, plain, named_start = started
        start = named_start if always_named else plain
        if always_named or there.resolve() != home.resolve():
            tail += f" --home {quote_path(home)}"
        return f"{start} {tail}"
    return f"petasos {with_home}"


def released_command(home: Path | None = None, *, replace: bool = False) -> str:
    """The README's install command, scoped to the home being discussed.

    Hermes refuses to install over an existing plugin directory unless told to
    ``replace`` it.
    """
    line = f"{RELEASED_COMMAND} --force" if replace else RELEASED_COMMAND
    return line if home is None else in_home(home, line)


def in_home(home: Path, line: str, *, always_named: bool = False) -> str:
    """``line``, a Hermes command with no home flag, pasted as one line for ``home``.

    The home is left out when a fresh shell reaches it anyway, unless
    ``always_named``, which is for a line to run later. A profile of
    the usual Hermes root is named with ``-p``, which every shell can run.
    Otherwise the line sets ``HERMES_HOME``. The Windows form of that is
    PowerShell's, and holds for the rest of that window.
    """
    if not always_named and fresh_shell_home(home) is None:
        return line
    root = home.parent.parent if home.parent.name == "profiles" else home
    profile = "default" if root == home else home.name
    for_profile = line.replace("hermes ", f"hermes -p {profile} ", 1)
    known = root == home or any(each.name == profile for each in profile_directories(root))
    if known and _usual_root(root):
        return for_profile
    if root == home and read_active_profile(root) is not None:
        # Given only a root, Hermes goes on to the profile last chosen there.
        line = for_profile
    if os.name == "nt":
        quoted = str(home).replace("'", "''")
        return f"$env:HERMES_HOME = '{quoted}'; {line}"
    return f"HERMES_HOME={quote_path(home)} {line}"


def _usual_root(root: Path) -> bool:
    """Whether Hermes looks for profiles under ``root`` without being told to."""
    inherited = os.environ.get("HERMES_HOME", "").strip()
    asked = profile_home(Path(inherited), "default") if inherited else root
    try:
        return hermes_root().resolve() == root.resolve() == asked.resolve()
    except (OSError, RuntimeError):
        return False


def quote_path(path: Path | str, *, shell: Literal["posix", "powershell"] | None = None) -> str:
    """One literal path argument for POSIX shells, or PowerShell on Windows."""
    text = str(path)
    if shell == "powershell" or (shell is None and os.name == "nt"):
        # A path of ordinary characters is the same word in every Windows shell.
        if _PLAIN_WINDOWS_PATH.fullmatch(text):
            return text
        return "'" + text.replace("'", "''") + "'"
    return shlex.quote(text)
