"""Match a command's words against a command rule."""

from __future__ import annotations

import fnmatch
import re
from typing import TYPE_CHECKING

from petasos.guard.mutations import _NAME_END
from petasos.guard.options import _received

if TYPE_CHECKING:
    from collections.abc import Sequence

    from petasos.guard.surface import CommandRule

# Words that name every plugin.
_ALL_NAMES = frozenset({"*", "--all", "-a", "all"})
# These refuse a command with an argument they do not know. A shell that keeps
# carriage returns passes one as an argument of its own where a Windows line is
# continued with a backslash. A shell that drops them gets its own reading.
_STRICT = frozenset({"hermes", "petasos"})
# A verb repeated behind more options than this is no command anybody writes. It counts
# as a match, so that a long one does not take long to read.
_MOST_STARTS = 8


def _rule_matches(argv: tuple[str, ...], rule: CommandRule) -> bool:
    """True when ``argv`` matches ``rule``. The caller has matched the program."""
    if len(argv) < len(rule.words):
        return False
    if rule.words[0] in _STRICT and "\r" in argv:
        return False
    if rule.requires_flag is not None and not any(
        word == rule.requires_flag or word.startswith(rule.requires_flag + "=") for word in argv
    ):
        return False
    starts = _after_verbs(argv, rule)
    if len(starts) > _MOST_STARTS:
        return True
    return any(_rest_matches(argv[start:], rule) for start in starts)


def _rest_matches(rest: tuple[str, ...], rule: CommandRule) -> bool:
    """True when ``rest``, the words after ``rule``'s verbs, are what the rule is about."""
    if rule.unless_flags:
        flags = frozenset(rule.unless_flags)
        if not flags.isdisjoint(_received(rest, flags)):
            return False
    positionals = [word for word in rest if not word.startswith("-")]
    if rule.no_positionals and _names_target(rest):
        return False
    if rule.tail is not None:
        # Hermes splits a key at each ``.``: ``approvals_backup`` is another key.
        key = positionals[0].casefold() if positionals else ""
        tail = rule.tail.casefold()
        if key != tail and not key.startswith(tail + "."):
            return False
    if rule.settings and not _may_set(rest, rule.settings):
        return False
    if rule.one_of:
        allowed = {item.casefold() for item in rule.one_of}
        if not positionals or positionals[0].casefold() not in allowed:
            return False
    if rule.name is None:
        return True
    if any(_names_plugin(word, rule.name, distribution=rule.kind == "package") for word in rest):
        return True
    return rule.bare and not _names_target(rest)


def _after_verbs(argv: tuple[str, ...], rule: CommandRule) -> Sequence[int]:
    """Each place where the words after ``rule``'s verbs may start; none without the verbs.

    A package manager takes its options before, between and after its verbs
    (``pip -q uninstall``, ``uv tool --quiet uninstall``), and so do Petasos and
    Hermes, which also take a ``--`` before any verb on newer versions of Python
    (``petasos config -- set``). Which options take a value differs by version,
    so each option is read both ways: with the next word as its value, and
    without. That can only add a match. Other programs' options are set aside
    before this, see ``_readings``.
    """
    verbs = [word.casefold() for word in rule.words[1:]]
    if rule.kind != "package" and rule.words[0] not in _STRICT:
        end = len(rule.words)
        return (end,) if [word.casefold() for word in argv[1:end]] == verbs else ()
    starts = {1}
    for verb in verbs:
        reached, starts = starts, set()
        for index in range(min(reached), len(argv)):
            if index not in reached:
                continue
            if argv[index].startswith("-"):
                reached.update((index + 1, index + 2))
            elif argv[index].casefold() == verb:
                starts.add(index + 1)
        if not starts:
            return ()
    return sorted(starts)


_PLAIN_SETTING = re.compile(r"[A-Za-z_][\w.]*")


def _may_set(rest: tuple[str, ...], settings: tuple[str, ...]) -> bool:
    """Whether the setting named in ``rest`` is one of ``settings`` or is not shown."""
    words = iter(rest)
    for word in words:
        if word.startswith("-"):
            # ``--home`` and ``--profile``, or a beginning of one, take the next word.
            if not word.startswith("--"):
                return True
            if len(word) > 2 and "=" not in word:
                next(words, None)
            continue
        return _PLAIN_SETTING.fullmatch(word) is None or word.casefold() in settings
    return True


def _names_target(rest: tuple[str, ...]) -> bool:
    """True when a word the program certainly receives names a target.

    This only decides whether a command with no target matches; a word
    anywhere that names the plugin still matches. A variable may be empty, so
    it names none.
    """
    return any(not word.startswith(("-", "$")) for word in _received(rest))


_WILDCARD = re.compile(r"[*?\[]")
_ARTIFACT_ENDINGS = (".whl", ".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip")


def _names_plugin(word: str, name: str, *, distribution: bool = False) -> bool:
    """True when ``word`` names the plugin, everything, or a source for it.

    A version, an extra or a reference after the name still names it
    (``petasos==0.1``, ``petasos[all]``, ``.../petasos.git@main``), and so
    does a built file for it (``petasos-0.1-py3-none-any.whl``).
    """
    folded = word.casefold()
    wanted = name.casefold()
    if distribution:
        wanted = re.sub(r"[-_.]+", "-", wanted)
    if folded in _ALL_NAMES:
        return True
    if "#" in word and word.rsplit("#", 1)[-1].strip("/").casefold() == wanted:
        return True
    for piece in (folded, folded.rstrip("/").rsplit("/", 1)[-1], *_repository(folded)):
        head = _NAME_END.split(piece, maxsplit=1)[0].removesuffix(".git")
        if distribution:
            head = re.sub(r"[-_.]+", "-", head)
        # A version after the name still names it in a file or a directory
        # (``petasos-1.2.tar.gz``, ``./petasos-1.2``). A bare word of that shape
        # is another distribution's name.
        versioned = "/" in folded or piece.endswith(_ARTIFACT_ENDINGS)
        if head == wanted or (versioned and re.match(re.escape(wanted) + r"-\d", head)):
            return True
        # The shell turns a wildcard into the names it matches, which are not
        # known here, so one that can match the name counts as the name. The
        # suffix of a built file is set aside (``petas*.whl``). A lone ``*``
        # in a folder says nothing about the name (``dist/*.whl``).
        if _WILDCARD.search(piece):
            stem = next(
                (piece.removesuffix(e) for e in _ARTIFACT_ENDINGS if piece.endswith(e)), ""
            )
            if (stem or piece).strip("*") and fnmatch.fnmatchcase(wanted, stem or piece):
                return True
    return False


def _repository(source: str) -> tuple[str, str]:
    """The last part of a source's repository path, with its revision set aside.

    A revision follows the repository after ``@`` or ``#`` and may itself
    hold ``/`` (``.../petasos@feature/x``). The path starts after a URL's
    host or an scp-style ``host:``, so a user before the host is not taken
    for a revision. Both the first ``@`` or ``#`` in the path and pip's
    reading, the fragment and then the last ``@``, are tried.
    """
    scheme = source.find("://")
    if scheme >= 0:
        slash = source.find("/", scheme + 3)
        path = source[slash:] if slash >= 0 else ""
    else:
        colon, slash = source.find(":"), source.find("/")
        path = source[colon + 1 :] if colon >= 0 and (slash < 0 or colon < slash) else source
    first = re.split(r"[@#]", path, maxsplit=1)[0]
    last = path.split("#", 1)[0].rsplit("@", 1)[0]
    return first.rstrip("/").rsplit("/", 1)[-1], last.rstrip("/").rsplit("/", 1)[-1]
