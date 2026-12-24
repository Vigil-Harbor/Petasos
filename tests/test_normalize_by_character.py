"""``normalize`` asks about each different character once, and answers as it did before.

Every scan goes through that function. The one it replaced is kept here, and the two
are compared on every character there is and on made-up mixtures.
"""

from __future__ import annotations

import itertools
import random
import unicodedata

import pytest

from petasos.model import NormalizedText
from petasos.normalize import (
    _HOMOGLYPH_TABLE,
    _LEET_TABLE_I,
    _LEET_TABLE_L,
    RTL_OVERRIDES,
    _is_strippable,
    _Kinds,
    normalize,
)


def _replace_strippable_runs_with_space(text: str) -> str:
    """Collapse each maximal run of ``_is_strippable`` characters to one U+0020."""
    out: list[str] = []
    in_run = False
    for ch in text:
        if _is_strippable(ch):
            if not in_run:
                out.append(" ")
                in_run = True
        else:
            out.append(ch)
            in_run = False
    return "".join(out)


def _leet_fold(text: str) -> tuple[str, ...]:
    """Return distinct i-then-l leet views, or none when no character folds."""
    view_i = text.translate(_LEET_TABLE_I)
    if view_i == text:
        return ()
    view_l = text.translate(_LEET_TABLE_L)
    return (view_i,) if view_l == view_i else (view_i, view_l)


def _by_place(
    text: str,
    *,
    nfkc: bool = True,
    strip_zero_width: bool = True,
    map_homoglyphs: bool = True,
    detect_rtl: bool = True,
    fold_leet: bool = True,
) -> NormalizedText:
    """``normalize`` as it was when it asked about every character at each place."""
    if not text:
        return NormalizedText(
            original=text,
            normalized=text,
            transformations_applied=(),
        )

    original = text
    transforms: list[str] = []

    # RTL detection precedes stripping so removed controls remain observable.
    rtl_detected = detect_rtl and bool(RTL_OVERRIDES & set(text))
    if rtl_detected:
        transforms.append("rtl_override_detected")

    stripped_count = 0
    if strip_zero_width:
        stripped_count = sum(1 for ch in text if _is_strippable(ch))
        if stripped_count > 0:
            text_after_strip = "".join(ch for ch in text if not _is_strippable(ch))
            transforms.append("invisible_chars_stripped")
        else:
            text_after_strip = text
    else:
        text_after_strip = text

    if nfkc:
        text_after_nfkc = unicodedata.normalize("NFKC", text_after_strip)
        if text_after_nfkc != text_after_strip:
            transforms.append("nfkc_normalized")
    else:
        text_after_nfkc = text_after_strip

    # NFKC can introduce strippable characters, requiring a second stripping pass.
    if strip_zero_width and nfkc:
        restrip_count = sum(1 for ch in text_after_nfkc if _is_strippable(ch))
        if restrip_count > 0:
            text_after_restrip = "".join(ch for ch in text_after_nfkc if not _is_strippable(ch))
            stripped_count += restrip_count
            transforms.append("nfkc_restrip_applied")
        else:
            text_after_restrip = text_after_nfkc
    else:
        text_after_restrip = text_after_nfkc

    if nfkc:
        text_nfd = unicodedata.normalize("NFD", text_after_restrip)
        mn_count = sum(1 for ch in text_nfd if unicodedata.category(ch) == "Mn")
        if mn_count > 0:
            text_stripped_mn = "".join(ch for ch in text_nfd if unicodedata.category(ch) != "Mn")
            text_after_mn = unicodedata.normalize("NFC", text_stripped_mn)
            transforms.append("combining_marks_stripped")
        else:
            text_after_mn = text_after_restrip
    else:
        text_after_mn = text_after_restrip

    if map_homoglyphs:
        text_after_homoglyph = text_after_mn.translate(_HOMOGLYPH_TABLE)
        if text_after_homoglyph != text_after_mn:
            transforms.append("homoglyph_mapped")
    else:
        text_after_homoglyph = text_after_mn

    confusables = text_after_homoglyph != text_after_mn

    # See docs/architecture/rationale.md, "Normalization views".
    leet_views: tuple[str, ...] = _leet_fold(text_after_homoglyph) if fold_leet else ()

    # See docs/architecture/rationale.md, "Normalization views".
    separator_views: tuple[str, ...] = ()
    composed_views: tuple[str, ...] = ()
    if stripped_count > 0:
        view = _replace_strippable_runs_with_space(original)
        if nfkc:
            view = unicodedata.normalize("NFKC", view)
            view = _replace_strippable_runs_with_space(view)
            view_nfd = unicodedata.normalize("NFD", view)
            mn_count = sum(1 for ch in view_nfd if unicodedata.category(ch) == "Mn")
            if mn_count > 0:
                view = unicodedata.normalize(
                    "NFC",
                    "".join(ch for ch in view_nfd if unicodedata.category(ch) != "Mn"),
                )
        if map_homoglyphs:
            view = view.translate(_HOMOGLYPH_TABLE)
        if view != text_after_homoglyph:
            separator_views = (view,)
            if fold_leet:
                already = {text_after_homoglyph, *leet_views, view}
                composed_views = tuple(v for v in _leet_fold(view) if v not in already)

    return NormalizedText(
        original=original,
        normalized=text_after_homoglyph,
        transformations_applied=tuple(transforms),
        invisible_chars_stripped=stripped_count,
        confusables_normalized=confusables,
        rtl_overrides_detected=rtl_detected,
        leet_views=leet_views,
        separator_views=separator_views,
        composed_views=composed_views,
    )


# What stands before a character can change what becomes of it.
_BEFORE = ("", "a", "3", " ", "\u0301", "\u200d")


@pytest.mark.parametrize("nth", range(len(_BEFORE)))
def test_every_character_gives_what_it_did(nth: int) -> None:
    before = _BEFORE[nth]
    for start in range(nth * 256, 0x110000, len(_BEFORE) * 256):
        text = "".join(before + chr(code) for code in range(start, min(start + 256, 0x110000)))
        assert normalize(text) == _by_place(text)
    for code in (*range(0x3100), *range(0xF900, 0x10000), *range(0xE0000, 0xE0200)):
        assert normalize(before + chr(code)) == _by_place(before + chr(code))


def test_mixtures_and_every_choice_of_steps_give_what_they_did() -> None:
    pick = random.Random(3)
    often = "\u200b\u200c\ufeff\u202e\u0301\u0323\u0430\u03b1\u015b\ufdfa"
    often += "\u3164\uffa0\u115f\U000e0100\ud800" + "013a !"
    pool = [*map(chr, range(0x3000)), *(often * 600)]
    steps = ("nfkc", "strip_zero_width", "map_homoglyphs", "detect_rtl", "fold_leet")
    choices = [
        dict(zip(steps, on, strict=True)) for on in itertools.product((True, False), repeat=5)
    ]
    for _ in range(300):
        text = "".join(pick.choices(pool, k=pick.choice((1, 2, 5, 30, 300))))
        for choice in choices:
            assert normalize(text, **choice) == _by_place(text, **choice)


def _asked(monkeypatch: pytest.MonkeyPatch, text: str) -> tuple[int, int]:
    """How often Python is asked about a character, now and before. The answers agree."""
    asked = 0
    category = unicodedata.category

    def count(character: str) -> str:
        nonlocal asked
        asked += 1
        return category(character)

    monkeypatch.setattr(unicodedata, "category", count)
    after = normalize(text)
    now = asked
    assert _by_place(text) == after
    return now, asked - now


# Counted and not timed, so a busy machine changes nothing.
def test_prose_asks_about_each_different_character_and_not_each_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = "The caf\u00e9 opens at 9, \u200b\u201cor so\u201d they say. "
    now, before = _asked(monkeypatch, line * 400)
    # Taking an accent off gives a letter and a mark that the line did not hold.
    assert now <= 2 * len({*line, *unicodedata.normalize("NFD", line)})
    assert before > 5 * len(line * 400)


def test_text_where_every_character_differs_asks_no_more_than_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    codes = [code for code in range(0x20000) if not 0xD800 <= code < 0xE000]
    random.Random(1).shuffle(codes)
    text = "".join(map(chr, codes))
    now, before = _asked(monkeypatch, text)
    assert now <= before

    # Remembering ever more characters costs more than asking about them.
    kinds = _Kinds()
    kinds.meet(text[:60_000])
    remembered = len(kinds._met)
    kinds.meet(text[60_000:])
    assert len(kinds._met) == remembered
