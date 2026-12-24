"""Share normalized search views and decoded finding shapes."""

from __future__ import annotations

from dataclasses import dataclass

from petasos.model import (
    NormalizedText,
    Position,
)


@dataclass(frozen=True)
class _DecodeCandidate:
    """A decoded plaintext to rescan through the injection/role-switch batteries.

    ``scan_text`` is what the patterns search. ``position`` is the span of a
    base64 or hex blob in the raw text. It is ``None`` for the ROT13 view, whose
    offsets are those of the normalized text. A finding from here quotes neither the
    carrier nor what it decodes to, because a credential can stand in both.
    """

    carrier: str
    scan_text: str
    position: Position | None


def _family_search_views(normalized: NormalizedText) -> tuple[str, ...]:
    """Canonical text, then unique separator extras."""
    views: list[str] = [normalized.normalized]
    seen = {normalized.normalized}
    for extra in normalized.separator_views:
        if extra not in seen:
            views.append(extra)
            seen.add(extra)
    return tuple(views)


def _extra_match_views(scan_text: str, nt: NormalizedText) -> tuple[str, ...]:
    """Unique separator/composed strings that differ from ``scan_text``."""
    extras: list[str] = []
    seen = {scan_text}
    for extra in (*nt.separator_views, *nt.composed_views):
        if extra not in seen:
            extras.append(extra)
            seen.add(extra)
    return tuple(extras)


def _separator_extras(scan_text: str, nt: NormalizedText) -> tuple[str, ...]:
    """Unique separator views that differ from ``scan_text``. No composed arm."""
    extras: list[str] = []
    seen = {scan_text}
    for extra in nt.separator_views:
        if extra not in seen:
            extras.append(extra)
            seen.add(extra)
    return tuple(extras)


def _decoded_position(
    cand: _DecodeCandidate, span: tuple[int, int], *, extra: bool
) -> Position | None:
    """Where the carrier stands. A view of another length has no offsets of its own."""
    if cand.position is not None or extra:
        return cand.position
    return Position(start=span[0], end=span[1])
