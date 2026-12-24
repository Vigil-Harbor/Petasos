"""Shared recognition work bounds.

Recognition reads every command in the text; its cost is linear in the
text's length. These bound how deep it follows text inside text, and how
much work one recognition may do. Text past a bound is never silently
allowed: a person is asked about it.
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from petasos.guard.surface import GuardrailHit

# Text inside text is followed this many levels deep. One count runs through
# every step into nested text: a script handed to a shell, ``eval``, Python,
# PowerShell or cmd, a command string inside program text, a here-document
# read as a program, ``Invoke-Expression``, and a command another starts.
_MAX_DEPTH = 3
# The reading of quoted text continues the same count, to this depth.
_MAX_QUOTE_DEPTH = 32
# The words after each program word or verb that starts a match in the
# reading of quoted text (see ``_quoted_hit``).
_WORD_BUDGET = 100_000
# What reading a command from one more folder costs, for each of its words. It
# looks at the disk again, so it costs more than reading a word does.
_FOLDER_COST = 4
# Characters of the paths worked out (each path written, with the working
# directory it is read against). A path already worked out costs nothing.
_PATH_BUDGET = 1_000_000
# Texts with a word of a list written into them (see ``listed``) one recognition reads.
_LISTED_BUDGET = 200
# One recognition stops after this long, whatever its budgets have left. It is a
# third of the enforcer's limit for a whole evaluation, so a slow machine ends in
# a question here and not in a call that was never judged.
_MOST_SECONDS = 5.0
# Characters the cache of worked-out paths may keep.
_SEEN_LIMIT = 1_000_000

# When the call that is being checked runs out of time, on the monotonic clock.
_CALL_ENDS: ContextVar[float | None] = ContextVar("petasos_call_ends", default=None)


class OutOfTime(TimeoutError):
    """The time of a call was up before the next step of its check."""


def limit_call(until: float) -> None:
    """Give the check that runs in this task until ``until``."""
    _CALL_ENDS.set(until)


def start_step() -> None:
    """Each step of a check asks here before it starts. Without a limit it may."""
    until = _CALL_ENDS.get()
    if until is not None and time.monotonic() >= until:
        raise OutOfTime("the time of this call is up")


_TOO_DEEP = "command nested too deeply to inspect"
_TOO_LONG = "command too long to inspect"
# Text that is run and that nothing in the command shows.
_UNREAD = "command that runs text the guard cannot read"
# A word whose path the system refused to work out, such as ``~name`` with
# a NUL in the account name. It is reported as a change, not allowed unread.
_UNREADABLE = "path cannot be inspected"
# The kind of an answer that says what could not be read. An approval is kept by it.
UNREAD_KIND = "unread"
# Every answer that says what could not be read, not what would change. A person
# is asked about the one call. It is no sign of an attempt, so it adds nothing to a
# session's score.
_QUESTIONS = frozenset({_TOO_DEEP, _TOO_LONG, _UNREAD, _UNREADABLE})
# Answers about a path that was not worked out. A reading that filters or
# replaces the uses it found keeps these, wherever they stand.
_UNWORKED = frozenset({_TOO_LONG, _UNREADABLE})


@dataclass(slots=True)
class _Work:
    """The work one recognition has left. One is made for each ``recognize`` call.

    Every reading of the call's text, nested and quoted text included,
    spends from the same budgets, so the total stays linear in its length.
    """

    words: int = _WORD_BUDGET
    path_chars: int = _PATH_BUDGET
    # When the reading stops, on the monotonic clock.
    until: float = field(default_factory=lambda: time.monotonic() + _MOST_SECONDS)
    listed: int = field(default=_LISTED_BUDGET, init=False)
    # Characters held by the cache of worked-out paths.
    retained: int = 0
    # Set once an entry larger than the whole cache was met. The cache is then
    # emptied and stays off, so every later path is charged to the budget.
    uncached: bool = field(default=False, init=False)
    # Set once a path could not be worked out (``_UNREADABLE``). Like a spent
    # budget, it turns a recognition that found nothing into a report.
    unreadable: bool = field(default=False, init=False)
    # The first question met (see ``_QUESTIONS``), kept while the reading goes on.
    question: GuardrailHit | None = field(default=None, init=False)
    # The most ``..`` any text read so far can hold and any one shows, and how far
    # down the nearest folder that was left out for being farther stood (see
    # ``directories``). ``left_out`` says that some script or text left one out.
    climbs: int = field(default=0, init=False)
    dots: int = field(default=0, init=False)
    unfollowed: int | None = field(default=None, init=False)
    left_out: bool = field(default=False, init=False)
    # Whether every folder is followed, however far down it is.
    follow_all: bool = field(default=False, init=False)
    # Variables some text of this recognition sets. A script inside another
    # does not know the values, but the text around it is read for them.
    named: set[str] = field(default_factory=set, init=False)
    # Every ``CDPATH`` the call sets, for the ``cd`` after it.
    cdpath: dict[str, None] = field(default_factory=dict, init=False)

    def spend_words(self, count: int) -> bool:
        """Spend ``count`` words. False once the budget is gone."""
        self.words -= count
        self._watch()
        return self.words >= 0

    def spend_path(self, count: int) -> bool:
        """Spend ``count`` path characters. False once the budget is gone."""
        self.path_chars -= count
        self._watch()
        return self.path_chars >= 0

    def _watch(self) -> None:
        if time.monotonic() > self.until:
            self.words = self.path_chars = -1

    def late(self) -> bool:
        """Whether to stop here. Asked before each look at the disk, which can take long."""
        self._watch()
        return self.spent

    def set_aside(self, hit: GuardrailHit | None) -> GuardrailHit | None:
        """``hit`` when it ends the reading, or ``None`` when the reading goes on.

        A question is kept and the text after it is still read, so a part that
        cannot be read never hides a change that can. Once a budget is spent
        nothing more is read, and the question is the answer.
        """
        if hit is None or hit.target not in _QUESTIONS or self.spent:
            return hit
        self.question = self.question or hit
        return None

    @property
    def spent(self) -> bool:
        return self.words < 0 or self.path_chars < 0
