"""The one way the guard looks at the disk while it reads a call."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

    from petasos.guard.bounds import _Work

_Place = TypeVar("_Place")
_Found = TypeVar("_Found")
_Unasked = TypeVar("_Unasked")


def look(
    work: _Work, ask: Callable[[_Place], _Found], place: _Place, unasked: _Unasked
) -> _Found | _Unasked:
    """What ``ask`` finds at ``place``, or ``unasked`` once the time is up.

    A look can take long on a slow disk, so the clock is read before each one. A
    look that is not made spends the budget of ``work``, and the reading then ends
    in a question whatever ``unasked`` is.
    """
    return unasked if work.late() else ask(place)
