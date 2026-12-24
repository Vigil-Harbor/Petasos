"""Try a pattern only where a word it needs occurs.

See docs/architecture/rationale.md, "Syntactic anchor soundness".
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StemGate:
    """Find any of a few lower-case word parts, whatever their case in the text."""

    stems: tuple[str, ...]

    def search(self, text: str) -> str | None:
        """Return the first listed word part the text holds, or ``None``."""
        lowered = text.lower()
        return next((stem for stem in self.stems if stem in lowered), None)


@dataclass(frozen=True, slots=True)
class Phrase:
    """A pattern and the word parts one of which every match of it holds.

    ``leading`` says that a match begins with one of them. Looking for a fixed
    word part is far cheaper than a pattern pass, so a leading phrase is tried
    at each place its first word occurs and nowhere else. When that word is as
    common as "do", ``needs`` names a rarer part that every match holds too.
    """

    stems: tuple[str, ...]
    pattern: re.Pattern[str]
    leading: bool
    needs: tuple[str, ...] = ()

    def search(self, text: str, lowered: str) -> re.Match[str] | None:
        """Return the leftmost match. ``lowered`` is ``text.lower()``."""
        if self.needs and not any(stem in lowered for stem in self.needs):
            return None
        # A few capitals change length in lower case, which moves every offset.
        if not self.leading or len(lowered) != len(text):
            return (
                self.pattern.search(text) if any(stem in lowered for stem in self.stems) else None
            )
        found: re.Match[str] | None = None
        for stem in self.stems:
            limit = len(lowered) if found is None else found.start()
            at = lowered.find(stem, 0, limit)
            while at != -1:
                match = self.pattern.match(text, at)
                if match is not None:
                    found = match
                    break
                at = lowered.find(stem, at + 1, limit)
        return found


@dataclass(frozen=True, slots=True)
class PhraseRule:
    """One rule made of phrases. The first phrase in the list to match wins."""

    phrases: tuple[Phrase, ...]

    def search(self, text: str) -> re.Match[str] | None:
        """Return the first phrase's match, or ``None``."""
        lowered = text.lower()
        for phrase in self.phrases:
            found = phrase.search(text, lowered)
            if found is not None:
                return found
        return None

    @property
    def stems(self) -> tuple[str, ...]:
        """Word parts one of which occurs in any text this rule matches."""
        return tuple(stem for phrase in self.phrases for stem in phrase.needs or phrase.stems)


def holds(*stems: str, pattern: str, flags: int = 0, needs: tuple[str, ...] = ()) -> Phrase:
    """A phrase with one of ``stems`` somewhere in it, and one of ``needs`` if given."""
    return Phrase(stems, re.compile(pattern, flags | re.IGNORECASE), leading=False, needs=needs)


def opens(*stems: str, pattern: str, flags: int = 0, needs: tuple[str, ...] = ()) -> Phrase:
    """A phrase that begins with one of ``stems``, and holds one of ``needs`` if given."""
    return Phrase(stems, re.compile(pattern, flags | re.IGNORECASE), leading=True, needs=needs)
