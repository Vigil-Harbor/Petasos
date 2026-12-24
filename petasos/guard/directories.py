"""Which of the folders a command may run in are worth following.

A ``cd`` can fail, so after one a later command runs in the folder it names or
in the one before it. Followed exactly, a chain of them doubles the folders at
each step. Most lead nowhere: nothing stands beneath a folder that is not on
the disk, so a later word reaches a protected path from there only by climbing
back out of it.
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

from petasos.guard.paths import _look, _Owned, _within

if TYPE_CHECKING:
    from collections.abc import Iterable

# What can stand for dots the text does not show: a variable, a substitution, a
# wildcard, a brace group, an escape.
_HIDES = re.compile(r"[$`*?\[{%\\]")


def most_climbs(text: str) -> int:
    """At least as many ``..`` as the words of ``text`` can hold between them.

    Quotes and escapes may stand between the two dots, so every dot counts. Each
    sign that can hide some may repeat all that the text shows, and two more.
    """
    shown = text.count(".") // 2
    return shown + len(_HIDES.findall(text)) * (shown + 2)


def followed(directories: Iterable[str], owned: _Owned, start: str) -> tuple[str, ...]:
    """``directories`` without those that lead no later word to a protected path.

    A folder is kept when it stands on the disk, when a protected path is at or
    beneath it, and when it is ``start``, where the text began. Any other is
    known by the nearest such folder above it and by how far beneath that it is:
    two that agree in both lead to the same places, so one is kept, and one
    farther down than the text can climb leads nowhere.
    """
    if owned.work.follow_all:
        return tuple(directories)
    climbs = owned.work.climbs
    kept: dict[tuple[str, int], str] = {}
    for directory in directories:
        here = directory
        down = 0
        while here != start and not _stands(here, owned):
            above = os.path.dirname(here)
            if above == here:
                break
            here = above
            down += 1
        if down > climbs and _within(here, (*owned.paths, *owned.links, *owned.spelled)):
            # Inside a protected folder every word names a part of it.
            down = climbs + 1
        elif down > climbs:
            nearest = owned.work.unfollowed
            owned.work.unfollowed = down if nearest is None else min(down, nearest)
            continue
        kept.setdefault((here, down), directory)
    return tuple(kept.values())


def _stands(place: str, owned: _Owned) -> bool:
    """Whether ``place`` is on the disk, or a protected path is at or beneath it."""
    if place not in owned.places:
        owned.places[place] = _look(place)
    if owned.places[place] is not None:
        return True
    known = (*owned.paths, *owned.links, *owned.spelled, *owned.made)
    return any(_within(item, (place,)) for item in known)
