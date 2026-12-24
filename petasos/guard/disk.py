"""The one way the guard looks at the disk while it reads a call.

On Windows a path may name another machine (``//host/share/x``). Such a path is
judged as it is written and not looked up. A machine this process works on is
looked at: one that holds the working folder, the user's home or the Hermes home.
A device path (``//?/...``) is looked at when it names a drive or a volume. Any
other may lead anywhere, so it is not looked up and a person is asked about it.
"""

from __future__ import annotations

import contextlib
import functools
import os
import re
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

    from petasos.guard.bounds import _Work

_Place = TypeVar("_Place")
_Found = TypeVar("_Found")
_Unasked = TypeVar("_Unasked")
_LOCAL = frozenset({"localhost", "wsl$", "wsl.localhost"})
_VOLUME = re.compile(r"volume\{[0-9a-f-]{36}\}", re.IGNORECASE)


def look(
    work: _Work, ask: Callable[[_Place], _Found], place: _Place, unasked: _Unasked
) -> _Found | _Unasked:
    """What ``ask`` finds at ``place``, or ``unasked`` once the time is up.

    A look can take long on a slow disk, so the clock is read before each one. A
    look that is not made spends the budget of ``work``, and the reading then ends
    in a question whatever ``unasked`` is.
    """
    return unasked if work.late() else ask(place)


def _elsewhere(path: str) -> bool:
    """Whether a look at ``path`` would reach another machine."""
    host = _host(path) if os.name == "nt" else None
    if host is None or host in _LOCAL:
        return False
    if not host:
        return True
    try:
        working = os.getcwd()
    except OSError:
        working = ""
    home = os.environ.get("HERMES_HOME", "")
    return host not in _own_hosts(working, os.path.expanduser("~"), home)


def _unplaced(path: str) -> bool:
    """Whether ``path`` is a device path that does not show which machine it is on."""
    return os.name == "nt" and _host(path) == ""


@functools.lru_cache(maxsize=8)
def _own_hosts(*folders: str) -> frozenset[str]:
    """The machines that hold ``folders``, also when a drive letter stands for one."""
    places = [*folders]
    for folder in filter(None, folders):
        with contextlib.suppress(OSError, ValueError):
            places.append(os.path.realpath(folder))
    return frozenset(host for place in places if (host := _host(place)))


def _host(path: str) -> str | None:
    """The machine a Windows path names, ``None`` for this one, or ``""`` when it does not show."""
    text = path.replace("/", "\\")
    if not text.startswith(("\\\\", "\\??\\")):
        return None
    text = text.lstrip("\\")
    if text.startswith(("?\\", ".\\", "??\\")):
        device, _, text = text.partition("\\")[2].partition("\\")
        # Windows lets ``..`` climb out of the drive to another device.
        if ".." in text.split("\\"):
            return ""
        if device[1:] == ":" or _VOLUME.fullmatch(device):
            return None
        if device.casefold() != "unc":
            return ""
        text = text.lstrip("\\")
    return text.partition("\\")[0].partition("@")[0].casefold()


def _is_folder_here(path: str) -> bool:
    return not _elsewhere(path) and os.path.isdir(path)


def _is_link_here(path: str) -> bool:
    return not _elsewhere(path) and os.path.islink(path)
