"""Write out what a PowerShell script puts together itself: variables, loops and pipes."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

_QUOTED = r"'(?:[^']|'')*'|\"(?:`.|[^\"`])*\""
_ITEM = rf"(?:{_QUOTED}|\$\w+|[\d.]+)"
_LIST = re.compile(rf"{_ITEM}(?:\s*,\s*{_ITEM})*", re.DOTALL)
_ITEMS = re.compile(_ITEM, re.DOTALL)
# What stands in front of a list that a variable takes, and behind one that is piped.
_TAKES = re.compile(
    r"\$(\w+)(?:\s*\+?=|\s+in\b)\s*(?:@?\(\s*)?\Z",
    re.IGNORECASE,
)
_PIPED = re.compile(r"\s{0,20}\)?\s{0,20}\|(?!\|)")
_FUNCTION = re.compile(
    r"\bfunction[ \t]+([\w-]+)(?:\s*\(([^()]*)\)|\s*\{\s*param\s*\(([^()]*)\))?", re.IGNORECASE
)
_COMMAND = re.compile(rf"(?:{_QUOTED}|[^;|\n{{}}'\"]|['\"])+", re.DOTALL)
_WORD = re.compile(rf"{_ITEM}|[^\s;|{{}}()'\"]+", re.DOTALL)
_USE = re.compile(rf"{_QUOTED}|`.|\$(?:\{{(\w+)\}}|(\w+)\b(?!:))(?!\s*\+?=(?!=))", re.DOTALL)
_BLOCK = re.compile(
    rf"{_QUOTED}|`.|\$\{{[^}}]*\}}|([{{}}]|\bparam\s*\([^()]*\))", re.DOTALL | re.IGNORECASE
)
# How far in front of a list its variable is looked for.
_NEAR = 200
# A value made of values is filled in this many times.
_MOST_LEVELS = 4


def values_written_out(
    script: str, charge: Callable[[int], None], pick: Callable[[Iterable[str]], list[str]]
) -> list[str]:
    """``script``, then once for each value of its variables, with that value in place.

    Each is given a second time with its blocks opened. ``$_`` is any value handed on
    by a pipe. The parameters of a function are any word it is called with. Only the
    values that ``pick`` keeps are written out.
    """
    values = {name: pick(dict.fromkeys(each)) for name, each in _values(script, charge).items()}
    readings = [script]
    for turn in range(max(map(len, values.values()), default=0)):
        now = {name: each[min(turn, len(each) - 1)] for name, each in values.items() if each}
        text = script
        for _level in range(_MOST_LEVELS):
            charge(len(text))
            text = _filled(text, now)
        readings.append(text)
    # A command in a block stands behind other words (``if ($x) { rm y }``), so each
    # text is also read with its blocks opened.
    opened = [_BLOCK.sub(lambda part: "\n" if part[1] else part[0], each) for each in readings]
    charge(sum(map(len, opened)))
    return list(dict.fromkeys((*readings, *opened)))


def _values(script: str, charge: Callable[[int], None]) -> dict[str, list[str]]:
    """Every value the text gives to each variable, as it is written."""
    values: dict[str, list[str]] = {}
    for given in _LIST.finditer(script):
        items = _ITEMS.findall(given[0])
        takes = _TAKES.search(script[max(0, given.start() - _NEAR) : given.start()])
        names = [takes[1]] if takes else []
        if _PIPED.match(script, given.end()):
            names += ["_", "psitem", "input"]
        for name in names:
            values.setdefault(name.casefold(), []).extend(items)
    functions: dict[str, list[str]] = {}
    for made in _FUNCTION.finditer(script):
        given_names = re.findall(r"\$(\w+)", made[2] or made[3] or "")
        functions.setdefault(made[1].casefold(), ["args"]).extend(given_names)
    for command in _COMMAND.findall(script) if functions else ():
        words = _WORD.findall(command)
        for name in functions.keys() & {word.casefold() for word in words}:
            for taken in functions[name]:
                charge(len(words))
                values.setdefault(taken.casefold(), []).extend(words)
    return values


def _filled(text: str, values: dict[str, str], *, inside: bool = False) -> str:
    """``text`` with ``values`` in place, or what is ``inside`` its double quotes."""

    def fill(use: re.Match[str]) -> str:
        whole = use[0]
        if whole[0] == '"' and not inside:
            return f'"{_filled(whole[1:-1], values, inside=True)}"'
        value = values.get((use[1] or use[2] or "").casefold())
        if value is None:
            return whole
        return value.strip("'\"") if inside else value

    return _USE.sub(fill, text)
