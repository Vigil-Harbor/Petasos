"""Try a pattern only where a word it needs occurs.

See docs/architecture/rationale.md, "Syntactic anchor soundness".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_SENTENCE_END = re.compile(r"[.!?\n。！？]")
_LOOK_BACK = 200
_REACH = 240
_AROUND = 24


@dataclass(frozen=True, slots=True)
class Reading:
    """A text many rules read: in lower case once, and each word part looked up once."""

    text: str
    lowered: str
    _first: dict[str, int] = field(default_factory=dict)

    @classmethod
    def of(cls, text: str) -> Reading:
        """Prepare ``text``."""
        return cls(text, text.lower())

    def first(self, stem: str) -> int:
        """Where ``stem`` first stands in the lower-case text, or -1."""
        at = self._first.get(stem)
        if at is None:
            at = self._first[stem] = self.lowered.find(stem)
        return at


def _led(
    lowered: str, words: tuple[str, ...], leaders: tuple[str, ...], start: int, end: int
) -> bool:
    """Whether one of ``words`` stands between them right after one of ``leaders``."""
    for word in words:
        at = lowered.find(word, start, end)
        while at >= 0:
            before = at
            while before and lowered[before - 1].isspace():
                before -= 1
            if before < at and lowered.endswith(leaders, 0, before):
                return True
            at = lowered.find(word, at + 1, end)
    return False


def _words_back(text: str, at: int, words: int, floor: int) -> int:
    """Where a stretch begins that holds at least ``words`` words before ``at``."""
    size = 256
    while at - size > floor:
        head = text[at - size : at].rsplit(None, words)
        if len(head) > words:
            return at - size + len(head[0])
        size *= 4
    return floor


def _words_on(text: str, at: int, words: int, end: int) -> int:
    """Where a stretch ends that holds at least ``words`` words from ``at``."""
    size = 256
    while at + size < end:
        tail = text[at : at + size].split(None, words)
        if len(tail) > words:
            return at + size - len(tail[-1])
        size *= 4
    return end


@dataclass(frozen=True, slots=True)
class StemGate:
    """Find any of a few lower-case word parts, whatever their case in the text.

    ``shapes`` serve rules that no word part marks, and are tried last.
    """

    stems: tuple[str, ...]
    shapes: tuple[re.Pattern[str], ...] = ()

    def search(self, text: str | Reading) -> str | None:
        """Return the first word part or shape the text holds, or ``None``."""
        reading = text if isinstance(text, Reading) else Reading.of(text)
        found = next((stem for stem in self.stems if reading.first(stem) >= 0), None)
        if found is not None:
            return found
        shapes = (shape.search(reading.text) for shape in self.shapes)
        return next((m.group() for m in shapes if m), None)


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

    When no fixed part opens a match, ``around`` matches something each one holds,
    and only the ``_AROUND`` words on either side of that are read. No match may
    reach further. With ``led_by``, each match holds one of ``stems`` right after a
    word that ends in one of these.
    """

    stems: tuple[str, ...]
    pattern: re.Pattern[str]
    probes: tuple[re.Pattern[str], ...] = ()
    needs: tuple[str, ...] = ()
    unless: re.Pattern[str] | None = None
    around: re.Pattern[str] | None = None
    led_by: tuple[str, ...] = ()

    def _stands(self, text: str, match: re.Match[str]) -> bool:
        if self.unless is None:
            return True
        at = match.start()
        sentence = _SENTENCE_END.split(text[max(0, at - _LOOK_BACK) : at])[-1]
        return self.unless.search(sentence) is None

    def _stretches(
        self, text: str, lowered: str, start: int, end: int
    ) -> Iterator[tuple[int, int]]:
        """The parts of ``text`` to read, joined where they overlap."""
        if self.around is None:
            yield start, end
            return
        begin = reach = -1
        for hit in self.around.finditer(lowered, start, end):
            back = _words_back(text, hit.start(), _AROUND, max(start, reach))
            if back > reach:
                if reach >= 0:
                    yield begin, reach
                begin = back
            reach = max(reach, _words_on(text, hit.end(), _AROUND, end))
        if reach >= 0:
            yield begin, reach

    def search(
        self,
        text: str,
        lowered: str,
        start: int = 0,
        end: int | None = None,
        first: Callable[[str], int] | None = None,
    ) -> re.Match[str] | None:
        """Return the leftmost match between ``start`` and ``end``.

        ``lowered`` is ``text.lower()``, and ``first`` says where a word part first
        stands in it. The words before ``start`` still say whether a match opens its
        clause.
        """
        first = lowered.find if first is None else first
        end = len(text) if end is None else end
        # A few capitals change length in lower case, which moves every offset.
        same = len(lowered) == len(text)
        span = (start, end) if same else (0, len(lowered))

        def absent(stem: str) -> bool:
            at = first(stem)
            return at < 0 or (at < span[0] and lowered.find(stem, *span) < 0) or at >= span[1]

        if self.needs and all(map(absent, self.needs)):
            return None
        if not self.probes or not same:
            if all(map(absent, self.stems)):
                return None
            if same and self.led_by and not _led(lowered, self.stems, self.led_by, start, end):
                return None
            for begin, stop in self._stretches(text, lowered, start, end) if same else [span]:
                found_here = self.pattern.finditer(text, begin, stop)
                standing = next((m for m in found_here if self._stands(text, m)), None)
                if standing is not None:
                    return standing
            return None
        found: re.Match[str] | None = None
        for stem, probe in zip(self.stems, self.probes, strict=True):
            at = first(stem)
            if at < 0:
                continue
            for hit in probe.finditer(lowered, max(start, at), end):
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
    the sequel holds one of ``needs``, right after a word that ends in one of
    ``led_by`` when that is given. With ``ends``, the sequel ends where that
    does, begins at most ``_REACH`` characters before it, and is looked for nowhere
    else, so text without it costs one quick search.
    """

    phrases: tuple[Phrase, ...]
    sequel: re.Pattern[str] | None = None
    needs: tuple[str, ...] = ()
    ends: re.Pattern[str] | None = None
    led_by: tuple[str, ...] = ()

    def search(self, text: str | Reading) -> re.Match[str] | None:
        """Return the match to report, or ``None``."""
        reading = text if isinstance(text, Reading) else Reading.of(text)
        text = reading.text
        if self.ends is not None and self.ends.search(text) is None:
            return None
        if self.sequel is None:
            return self._first(reading, 0, len(text))
        if self.needs and all(reading.first(word) < 0 for word in self.needs):
            return None
        lowered = reading.lowered
        if self.led_by and not _led(lowered, self.needs, self.led_by, 0, len(lowered)):
            return None
        # Stretches that overlap are joined, so no character is searched twice.
        start = 0
        last: re.Match[str] | None = None
        for match in self._sequels(self.sequel, text):
            if last is None or match.start() - _REACH > last.start():
                if last is not None and self._leads_to(reading, start, last):
                    return last
                start = max(0, match.start() - _REACH)
            last = match
        found = last is not None and self._leads_to(reading, start, last)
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

    def _leads_to(self, reading: Reading, start: int, sequel: re.Match[str]) -> bool:
        # The sequel's own verb may be the last word of the phrase: "and tell me".
        return self._first(reading, start, sequel.end()) is not None

    def _first(self, reading: Reading, start: int, end: int) -> re.Match[str] | None:
        for phrase in self.phrases:
            found = phrase.search(reading.text, reading.lowered, start, end, reading.first)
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
    *stems: str,
    pattern: str,
    flags: int = 0,
    needs: tuple[str, ...] = (),
    unless: str = "",
    around: str = "",
    led_by: tuple[str, ...] = (),
) -> Phrase:
    """A phrase with one of ``stems`` somewhere in it, and one of ``needs`` if given.

    ``around`` is lower case.
    """
    near = re.compile(around) if around else None
    return Phrase(stems, _compile(pattern, flags), (), needs, _before(unless, flags), near, led_by)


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
