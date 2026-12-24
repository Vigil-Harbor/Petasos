"""Try a pattern only where a word it needs occurs.

See docs/architecture/rationale.md, "Syntactic anchor soundness".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

_SENTENCE_END = re.compile(r"[.!?\n。！？]")
_LOOK_BACK = 200
_REACH = 240


@dataclass(frozen=True, slots=True)
class StemGate:
    """Find any of a few lower-case word parts, whatever their case in the text.

    ``shapes`` serve rules that no word part marks, and are tried last.
    """

    stems: tuple[str, ...]
    shapes: tuple[re.Pattern[str], ...] = ()

    def search(self, text: str) -> str | None:
        """Return the first word part or shape the text holds, or ``None``."""
        lowered = text.lower()
        found = next((stem for stem in self.stems if stem in lowered), None)
        if found is not None:
            return found
        return next((m.group() for shape in self.shapes if (m := shape.search(text))), None)


@dataclass(frozen=True, slots=True)
class Phrase:
    """A pattern and the word parts one of which every match of it holds.

    ``probes``, one for each word part, say that a match begins with one of
    them. Looking for a fixed word part is far cheaper than a pattern pass, so
    the pattern is tried where a probe hits and nowhere else. A probe may also
    read the words that follow, once, for every choice the pattern has. When
    the first word is as common as "do", ``needs`` names a rarer part that every
    match holds too. A match is dropped when ``unless`` occurs before it in the
    same sentence.
    """

    stems: tuple[str, ...]
    pattern: re.Pattern[str]
    probes: tuple[re.Pattern[str], ...] = ()
    needs: tuple[str, ...] = ()
    unless: re.Pattern[str] | None = None

    def _stands(self, text: str, match: re.Match[str]) -> bool:
        if self.unless is None:
            return True
        at = match.start()
        sentence = _SENTENCE_END.split(text[max(0, at - _LOOK_BACK) : at])[-1]
        return self.unless.search(sentence) is None

    def search(
        self, text: str, lowered: str, start: int = 0, end: int | None = None
    ) -> re.Match[str] | None:
        """Return the leftmost match between ``start`` and ``end``.

        ``lowered`` is ``text.lower()``. The words before ``start`` still say
        whether a match opens its clause.
        """
        end = len(text) if end is None else end
        # A few capitals change length in lower case, which moves every offset.
        same = len(lowered) == len(text)
        span = (start, end) if same else (0, len(lowered))
        if self.needs and all(lowered.find(stem, *span) < 0 for stem in self.needs):
            return None
        if not self.probes or not same:
            if all(lowered.find(stem, *span) < 0 for stem in self.stems):
                return None
            found_here = self.pattern.finditer(text, start, end)
            return next((m for m in found_here if self._stands(text, m)), None)
        found: re.Match[str] | None = None
        for probe in self.probes:
            for hit in probe.finditer(lowered, start, end):
                if found is not None and hit.start() >= found.start():
                    break
                match = self.pattern.match(text, hit.start(), end)
                if match is not None and self._stands(text, match):
                    found = match
                    break
        return found


@dataclass(frozen=True, slots=True)
class PhraseRule:
    """One rule made of phrases. The first phrase in the list to match wins.

    With a ``sequel`` a phrase counts only when that pattern follows within
    ``_REACH`` characters, and the match reported is the sequel's. Every match of
    the sequel holds one of ``needs``. With ``ends``, the sequel ends where that
    does, begins at most ``_REACH`` characters before it, and is looked for nowhere
    else, so text without it costs one quick search.
    """

    phrases: tuple[Phrase, ...]
    sequel: re.Pattern[str] | None = None
    needs: tuple[str, ...] = ()
    ends: re.Pattern[str] | None = None

    def search(self, text: str) -> re.Match[str] | None:
        """Return the match to report, or ``None``."""
        if self.ends is not None and self.ends.search(text) is None:
            return None
        lowered = text.lower()
        if self.sequel is None:
            return self._first(text, lowered, 0, len(text))
        if self.needs and not any(word in lowered for word in self.needs):
            return None
        # Stretches that overlap are joined, so no character is searched twice.
        start = 0
        last: re.Match[str] | None = None
        for match in self._sequels(self.sequel, text):
            if last is None or match.start() - _REACH > last.start():
                if last is not None and self._leads_to(text, lowered, start, last):
                    return last
                start = max(0, match.start() - _REACH)
            last = match
        found = last is not None and self._leads_to(text, lowered, start, last)
        return last if found else None

    def _sequels(self, sequel: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
        if self.ends is None:
            yield from sequel.finditer(text)
            return
        # Joined where they overlap, as above.
        start = end = 0
        for match in self.ends.finditer(text):
            if match.start() - _REACH > end:
                yield from sequel.finditer(text, start, end)
                start = match.start() - _REACH
            end = match.end()
        yield from sequel.finditer(text, start, end)

    def _leads_to(self, text: str, lowered: str, start: int, sequel: re.Match[str]) -> bool:
        # The sequel's own verb may be the last word of the phrase: "and tell me".
        return self._first(text, lowered, start, sequel.end()) is not None

    def _first(self, text: str, lowered: str, start: int, end: int) -> re.Match[str] | None:
        for phrase in self.phrases:
            found = phrase.search(text, lowered, start, end)
            if found is not None:
                return found
        return None

    @property
    def stems(self) -> tuple[str, ...]:
        """Word parts one of which occurs in any text this rule matches."""
        if self.sequel is not None:
            return self.needs
        return tuple(stem for phrase in self.phrases for stem in phrase.needs or phrase.stems)


def holds(
    *stems: str, pattern: str, flags: int = 0, needs: tuple[str, ...] = (), unless: str = ""
) -> Phrase:
    """A phrase with one of ``stems`` somewhere in it, and one of ``needs`` if given."""
    return Phrase(stems, _compile(pattern, flags), (), needs, _before(unless, flags))


def opens(
    *stems: str,
    pattern: str,
    flags: int = 0,
    needs: tuple[str, ...] = (),
    unless: str = "",
    then: str = "",
) -> Phrase:
    """A phrase that begins with one of ``stems``, and holds one of ``needs`` if given.

    ``then`` is lower case, matches what follows the word part in every match,
    and may match more.
    """
    ahead = f"(?={then})" if then else ""
    probes = tuple(re.compile(re.escape(stem) + ahead) for stem in stems)
    return Phrase(stems, _compile(pattern, flags), probes, needs, _before(unless, flags))


def _compile(pattern: str, flags: int) -> re.Pattern[str]:
    return re.compile(pattern, flags | re.IGNORECASE)


def _before(unless: str, flags: int) -> re.Pattern[str] | None:
    return _compile(unless, flags) if unless else None
