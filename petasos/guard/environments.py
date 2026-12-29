"""A ``pip`` or ``uv`` command aimed at a protected Python environment.

Protecting the environment folder catches a command that names a path
inside it as an operand. The usual ways of running an installer on an
environment name it elsewhere, so this rule reads three places, and only
these (see docs/architecture/guardrail-integrity.md, "What is not built"):

- the program word, when it holds a path separator (``<env>/bin/pip``,
  ``<env>/bin/python -m pip``);
- the value of ``--python`` or ``-p`` (``uv pip install --python <env>/bin/python``);
- the value of an assignment in front of the command, read as a path list
  (``VIRTUAL_ENV=<env> uv pip install``, ``PATH=<env>/bin:$PATH pip install``).

A read-only command is left alone.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from petasos.guard.bounds import _TOO_LONG, _UNREADABLE
from petasos.guard.paths import _clean, _expand_path, _leads, _Owned, _Unreadable, _within
from petasos.guard.shell_parse import _program, _python_module
from petasos.guard.surface import GuardrailHit, GuardrailSurface

if TYPE_CHECKING:
    from collections.abc import Mapping

# ``tree`` and ``compile`` are ``uv``'s. ``uv pip tree`` is read as ``pip tree`` too.
_PIP_READS = frozenset(
    {"list", "show", "freeze", "check", "inspect", "index", "help", "download", "hash", "debug"}
    | {"compile", "tree"}
)
_UV_PIP_READS = frozenset({"list", "show", "freeze", "tree", "check", "compile"})
_PYTHON_OPTIONS = frozenset({"--python", "-p"})
# Options without a value that may stand before the verb.
_PLAIN_OPTIONS = frozenset(
    {"-q", "--quiet", "-v", "--verbose", "--isolated", "--no-color", "--no-progress", "--offline"}
    | {"--disable-pip-version-check", "--no-input", "--no-cache-dir", "--no-config"}
)


def _first_word(words: tuple[str, ...]) -> tuple[str | None, int]:
    """The first word that is not an option, and its index.

    ``--python`` and ``-p`` take the next word as their value; no other option does.
    """
    index = 0
    while index < len(words):
        word = words[index]
        if word in _PYTHON_OPTIONS:
            index += 2
            continue
        if not word.startswith("-"):
            return word, index
        index += 1
    return None, index


def _read_only(tool: str, words: tuple[str, ...]) -> bool:
    """Whether the ``pip``, ``uv`` or ``uvx`` command with these arguments only reads."""
    if tool == "uvx":
        return False
    verb, index = _first_word(words)
    if verb is None:
        return True
    if tool == "pip":
        return verb.casefold() in _PIP_READS
    if verb.casefold() != "pip":
        return False
    verb, _index = _first_word(words[index + 1 :])
    return verb is None or verb.casefold() in _UV_PIP_READS


def _without_examined(argv: tuple[str, ...]) -> tuple[str, ...]:
    """``argv`` without the environment a ``pip`` or ``uv pip`` command only looks at.

    ``uv pip list --python <env>`` reads the environment and changes nothing in
    it. Every other word stays, because a listing can still write elsewhere
    (``--log``, ``--output-file``). So does the environment when an option this
    does not know stands before the verb: its value could pass for the verb.
    """
    found = _installer(argv) if argv else None
    if found is None or found[0] == "uvx":
        return argv
    tool, arguments = found
    kept: list[str] = []
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if word in _PYTHON_OPTIONS:
            index += 2
            continue
        if not word.startswith(("--python=", "-p")):
            kept.append(word)
        index += 1
    # ``uv pip list`` is also read as the ``pip list`` it stands for.
    verbs = [word for word in kept if word not in _PLAIN_OPTIONS]
    if tool == "uv":
        if verbs[:1] != ["pip"]:
            return argv
        del verbs[0]
    if not verbs or verbs[0].casefold() not in _PIP_READS:
        return argv
    return (*argv[: len(argv) - len(arguments)], *kept)


def _installer(written: tuple[str, ...]) -> tuple[str, tuple[str, ...]] | None:
    """The tool (``pip``, ``uv`` or ``uvx``) and its arguments, or ``None`` for another program."""
    program = _program(written[0])
    if program == "python":
        module = _python_module(written)
        if not module:
            return None
        program, arguments = _program(module[0]), module[1:]
    else:
        arguments = written[1:]
    if program not in {"pip", "uv", "uvx"}:
        return None
    return program, arguments


def _separated(value: str) -> bool:
    return "/" in value or (os.name == "nt" and "\\" in value)


def _path_list(value: str) -> list[str]:
    """``value`` split at the path-list separator.

    On Windows at ``;`` and at a ``:`` that is not a drive letter's, which
    Git Bash uses.
    """
    if os.name != "nt":
        return value.split(":")
    pieces: list[str] = []
    for part in value.split(";"):
        start = 0
        for index, char in enumerate(part):
            if char != ":":
                continue
            if index == start + 1 and part[start].isalpha():
                continue
            pieces.append(part[start:index])
            start = index + 1
        pieces.append(part[start:])
    return pieces


def _places(
    written: tuple[str, ...], arguments: tuple[str, ...], assignments: list[str]
) -> list[str]:
    # A bare program word is looked up on PATH. The other two are paths even
    # without a separator: ``UV_PROJECT_ENVIRONMENT=venv`` is ``./venv``.
    places = [written[0]] if _separated(written[0]) else []
    for index, word in enumerate(arguments):
        if word in _PYTHON_OPTIONS and index + 1 < len(arguments):
            places.append(arguments[index + 1])
        elif word.startswith("--python="):
            places.append(word.partition("=")[2])
    for value in assignments:
        places.extend(_path_list(value))
    return [place for place in places if place]


def _readings(value: str, owned: _Owned, env: Mapping[str, str], cwd: str) -> list[str]:
    """``value`` whole, and as its parent folder with the last part put back.

    Links are resolved, so an interpreter linked out of the environment no
    longer names it whole; its folder still does.
    """
    readings = list(_expand_path(value, owned, env, cwd))
    trimmed = value.rstrip("/\\") or value
    parent, _sep, last = trimmed.replace("\\", "/").rpartition("/")
    if last and parent:
        readings.extend(
            os.path.join(folder, os.path.normcase(last))
            for folder in _expand_path(parent, owned, env, cwd)
        )
    return readings


def environment_hit(
    written: tuple[str, ...],
    assignments: list[str],
    owned: _Owned,
    surface: GuardrailSurface,
    env: Mapping[str, str],
    cwd: str,
) -> GuardrailHit | None:
    """A ``package`` change when ``written`` installs into one of ``surface.environments``.

    ``written`` is the command after its wrappers; ``assignments`` are the
    values assigned in front of it, through ``env`` too.
    """
    if not surface.environments or not written:
        return None
    found = _installer(written)
    if found is None:
        return None
    tool, arguments = found
    if _read_only(tool, arguments):
        return None
    places = _places(written, arguments, assignments)
    if not places:
        return None
    folders = sorted(surface.environments)
    normalized = [_leads(_clean(folder), owned.places, owned.work) for folder in folders]
    for place in places:
        if not owned.work.spend_path(2 * (len(place) + len(cwd))):
            return GuardrailHit("settings", _TOO_LONG)
        try:
            readings = _readings(place, owned, env, cwd)
        except _Unreadable:
            return GuardrailHit("settings", _UNREADABLE)
        for folder, key in zip(folders, normalized, strict=True):
            if any(_within(reading, (key,)) for reading in readings):
                return owned.new("package", folder)
    return None


__all__ = ["environment_hit"]
