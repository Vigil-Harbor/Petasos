"""Write out what cmd puts together itself: ``%NAME%``, ``!NAME!`` and ``for`` loops."""

from __future__ import annotations

import ntpath
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

# ``%NAME%`` or ``!NAME!``, with the part after a colon that cuts or changes the value.
_VALUE = re.compile(r"([%!])([^%!\s:=]+)(?::([^%!\n]*))?\1")
_SET = re.compile(r"""\bset\s+"?([^\s"=&|<>]{1,64})=([^"&|<>\n]*)""", re.IGNORECASE)
_LOOP = re.compile(
    r"\bfor\s+(?:/([a-z])\s+)?((?:\"[^\"\n]*\"|[^\s\"%]+)\s+)?%%?([a-z])\s+in\s*\(([^)]*)\)\s*do\b",
    re.IGNORECASE,
)
_ITEM = re.compile(r"\"[^\"]*\"|[^\s,;=\"]+")
# Stands for a value this text does not show. No environment has the name.
_NOT_SHOWN = "%petasos-not-shown%"


def filled(text: str, value_of: Callable[[str], str | None], charge: Callable[[int], None]) -> str:
    """``text`` with each value ``value_of`` knows in place, cut or changed as cmd does it."""

    def fill(match: re.Match[str]) -> str:
        value, change = value_of(match[2]), match[3] or ""
        if value is None:
            return match[0]
        charge(len(value) * (len(change) + 1))
        return _changed(value, change)

    return _VALUE.sub(fill, text)


def _changed(value: str, change: str) -> str:
    """``%NAME:~2,4%`` is a part of the value, ``%NAME:old=new%`` replaces in it."""
    if cut := re.fullmatch(r"~\s*(-?\d{1,9})?(?:,\s*(-?\d{1,9}))?\s*", change):
        value = value[int(cut[1] or 0) :]
        return value if cut[2] is None else value[: int(cut[2])]
    old, equals, new = change.partition("=")
    if not old or not equals:
        return value
    pattern = ".*?" + re.escape(old[1:]) if old[0] == "*" else re.escape(old)
    return re.sub(pattern, lambda _match: new, value, count=old[0] == "*", flags=re.I | re.S)


def written_out(script: str, charge: Callable[[int], None]) -> list[str]:
    """``script``, then each way it reads with its own loops and ``set`` commands done.

    cmd fills in ``%NAME%`` before the line runs, so a value set on the line is
    seen by ``call``, by ``!NAME!`` and by another cmd it starts. The text is
    also judged as written, where the environment's value counts.
    """
    readings = [script]
    left = [script]
    while left:
        text = left.pop()
        loop = _LOOP.search(text)
        if loop is not None:
            left += _turns(text, loop, charge)
            continue
        values: dict[str, str] = {}

        def held(name: str, values: dict[str, str] = values) -> str | None:
            return values.get(name.casefold())

        for name, value in _SET.findall(text):
            values[name.casefold()] = filled(value, held, charge)
        readings.append(filled(text, held, charge))
    return list(dict.fromkeys(readings))


def _turns(text: str, loop: re.Match[str], charge: Callable[[int], None]) -> list[str]:
    """``text`` once for each value of its first loop, with that value in place."""
    kind, options, letter, given = loop.groups()
    items = [item.strip('"') for item in _ITEM.findall(given)]
    head, body = text[: loop.start()], text[loop.end() :]
    if (kind or "").lower() == "f":
        inner = given.strip()
        if inner[:1] in {"'", "`"}:
            # The lines come from a command, which runs as well.
            head += f" {inner[1:-1]} & "
        items = inner.strip('"').split() if inner[:1] == '"' else [_NOT_SHOWN]
        if "tokens" in (options or "").lower():
            # The words after the first go to the letters after this one.
            items = [_NOT_SHOWN]
            letter = f"[{letter}-{'Z' if letter.isupper() else 'z'}]"
    used = re.compile(rf"%%?(?:~([a-zA-Z]*))?{letter}")

    def turn(item: str) -> str:
        charge(len(text) + body.count("%") * len(item))
        stem, suffix = ntpath.splitext(ntpath.basename(item))
        parts = {"n": stem, "x": suffix, "nx": stem + suffix}
        return head + used.sub(lambda match: parts.get((match[1] or "").lower(), item), body)

    return [turn(item) for item in items or [_NOT_SHOWN]]


def not_shown(word: str) -> list[str]:
    """``word`` cut at each value nothing here shows. More than one piece means it has some."""
    return _VALUE.sub("\0", word).split("\0")
