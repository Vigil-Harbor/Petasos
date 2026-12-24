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
from contextlib import contextmanager
from typing import TYPE_CHECKING

from petasos.guard import disk
from petasos.guard.paths import UNSEEN, _from_unseen, _look, _Owned, _within

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from petasos.guard.bounds import _Work

_CLIMB = re.compile(r"(?<![\w.])\.\.(?![\w.])")
# More steps up than this in what ``find`` runs are asked about, not followed.
_MOST_CLIMBS = 16
# What can stand for dots the text does not show: a variable, a substitution, a
# wildcard, a brace group, an escape.
_HIDES = re.compile(r"[$`*?\[{%\\]")


def most_climbs(text: str, around: int = 0) -> int:
    """At least as many ``..`` as the words of ``text`` can hold between them.

    Quotes and escapes may stand between the two dots, so every dot counts. Each
    sign that can hide some may repeat all that the text shows, all that the text
    around it shows (``around``), and two more.
    """
    shown = _shown(text)
    return shown + len(_HIDES.findall(text)) * (shown + around + 2)


def _shown(text: str) -> int:
    return text.count(".") // 2


def note_climbs(text: str, work: _Work) -> None:
    """Count ``text`` among what is read."""
    work.climbs = max(work.climbs, most_climbs(text, work.dots))
    work.dots = max(work.dots, _shown(text))


@contextmanager
def folders_for(
    script: str, reached: Iterable[str], owned: _Owned, start: str
) -> Iterator[tuple[str, ...]]:
    """The folders of ``reached`` that may lead ``script`` to a protected path.

    Only the climbs of the script count, and of the text read inside the block. When
    that text climbs out of a folder left out here, the whole call is read again
    with every folder (see ``_read`` in ``guardrail``).
    """
    work = owned.work
    around, nearest = work.climbs, work.unfollowed
    work.climbs, work.unfollowed = most_climbs(script, work.dots), None
    yield followed(reached, owned, start)
    beyond = work.unfollowed is not None and work.climbs >= work.unfollowed
    work.climbs, work.unfollowed = max(around, work.climbs), 0 if beyond else nearest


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
    # Many of them share the folders above.
    stands = {start: True}
    for directory in directories:
        here = directory
        down = 0
        while True:
            if here not in stands:
                stands[here] = _stands(here, owned)
            if stands[here]:
                break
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
            owned.work.left_out = True
            continue
        kept.setdefault((here, down), directory)
    return tuple(kept.values())


def holding(owned: _Owned) -> list[str]:
    """Every folder a protected path stands under."""
    found: dict[str, None] = {}
    for path in (*owned.paths, *owned.roots):
        folder = os.path.dirname(path)
        while folder not in found:
            found[folder] = None
            folder = os.path.dirname(folder)
    return list(found)


def at_and_below(folders: list[str], words: tuple[str, ...]) -> list[str] | None:
    """``folders``, and as far below each as ``..`` in ``words`` can climb back from.

    ``None`` when the words show more steps up than are followed.
    """
    if sum(len(_CLIMB.findall(word)) for word in words) > _MOST_CLIMBS:
        return None
    climbs = min(most_climbs(" ".join(words)), _MOST_CLIMBS)
    return [
        os.path.join(folder, *["_"] * steps) for steps in range(climbs + 1) for folder in folders
    ]


def _stands(place: str, owned: _Owned) -> bool:
    """Whether ``place`` is on the disk, or a protected path is at or beneath it.

    One in a folder that is not known is judged by where its name may stand.
    """
    if place.startswith(UNSEEN):
        near = _from_unseen(place, owned, removed=True)
        return place == UNSEEN or any(_stands(item, owned) for item in near)
    if place not in owned.places:
        owned.places[place] = disk.look(owned.work, _look, place, place)
    if owned.places[place] is not None:
        return True
    known = (*owned.paths, *owned.links, *owned.spelled, *owned.made)
    return any(_within(item, (place,)) for item in known)
