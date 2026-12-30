"""Recognise a tool call that would change a guardrail.

The guard stays host-agnostic. A host supplies the paths and the command
patterns that belong to it. Petasos's own package files and its own commands
are recognised here. A shell command that names a protected path is a change
unless the program is a plain reader and is used as one. So is a command that
names a directory holding a protected path, or a wildcard that covers one,
when that directory is inside a root the host names (its home). Further up it
is a change for a program that moves or removes what it is given whole; the
account's home and ``/`` are left to the destructive-command rules.
A redirect into a protected path is always a change. A path that only appears
inside text the command writes somewhere else is not.

Program text (``execute_code``, ``python``, and ``python -c``) is not read as
a shell line. Embedded commands are judged as shell, and any protected path
the text names is a change. Python is not treated as read-only.

Recognition is the plain forms and the cheap disguises: quotes joined inside
a word, a backslash before an ordinary character, an environment-variable
prefix, ``sh -c``, ``eval``, a script handed to PowerShell or cmd, a program
started by another (``timeout 5 hermes ...``), a relative path, a ``cd``
earlier in the same command, ``~``,
``$HERMES_HOME``, a subshell, and commands chained with ``&&``, ``||``, ``;``,
``&`` or ``|``. It is not a sandbox. Encoded payloads, aliases, command
substitution inside double quotes, and a path assembled at runtime from
separate pieces are not matched."""

from __future__ import annotations

import logging
import os
import re
import shlex
import threading
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from petasos.guard.bounds import (
    _QUESTIONS,
    _TOO_DEEP,
    _TOO_LONG,
    _UNREAD,
    _UNREADABLE,
    UNREAD_KIND,
    _Work,
)
from petasos.guard.paths import (
    UNSEEN,
    _match_path,
    _Owned,
    _owned,
    _Unreadable,
    _written_paths,
    folders_near,
)
from petasos.guard.program import _is_code_tool
from petasos.guard.shell import (
    _command_change,
    _each_command,
    _judge_code,
    _quoted_hit,
    _rules_for,
    _unread_change,
    named_change,
)
from petasos.guard.shell_parse import _program, _Simple
from petasos.guard.surface import GuardrailHit, GuardrailSurface, package_roots
from petasos.guard.typed import EDITS, typed_text

if TYPE_CHECKING:
    from collections.abc import Iterable


_READ_TOOLS = frozenset(
    {
        "file_read",
        "read",
        "read_file",
        "read_terminal",
        "search_files",
        "vision_analyze",
        "web_extract",
        "web_search",
    }
)
_PATH_KEYS = frozenset(
    {
        "dest",
        "destination",
        "dir",
        "directory",
        "file",
        "file_path",
        "filename",
        "filepath",
        "new_path",
        "old_path",
        "path",
        "source",
        "src",
        "target",
    }
)
_COMMAND_KEYS = frozenset({"cmd", "code", "command", "input", "script"})
_WRITE_TOOLS = frozenset(
    {
        "chmod",
        "create_file",
        "delete_file",
        "edit_file",
        "file_write",
        "move_file",
        "patch",
        "write",
        "write_file",
    }
)
_CALL = re.compile(r"[A-Za-z_]\w*\(")
# What can run a command after one written later.
_OUT_OF_ORDER = re.compile(
    r"\b(?:for|while|until|select|function|trap)\b|\(\s*\)|(?<![&>])&(?![&>])"
)
# What fills in words or commands that are not in the text.
_FILLED_IN = re.compile(r"`|\$\(|[<>]\(|\b(?:alias|eval|parallel|source|xargs)\b")
# Tools that remove or move a whole directory, so a directory that holds a
# protected path counts.
_TREE_TOOLS = frozenset({"chmod", "delete_file", "move_file"})
# A plain command (see ``_plain_command``): words of plain characters, and a
# program word that is one such word or an absolute path of them.
_PLAIN_WORD = re.compile(r"[A-Za-z0-9._-]+")
# A plain command is short; longer text is never one and is not split.
_PLAIN_MAX_CHARS = 4096
_POSIX_PROGRAM = re.compile(r"/(?:[A-Za-z0-9._-]+/)*([A-Za-z0-9._-]+)")
_WINDOWS_PROGRAM = re.compile(r"[A-Za-z]:([\\/])(?:[A-Za-z0-9._-]+\1)*([A-Za-z0-9._-]+)")


@dataclass(frozen=True)
class CheckFailure:
    """Recognition could not run; this is distinct from a clean no-hit."""

    cause: str


@dataclass(frozen=True)
class _Arguments:
    """Texts extracted once, shared by every reading of this recognition."""

    commands: list[tuple[str | tuple[str, ...], bool]]
    paths: list[str | tuple[str, ...]]


class CheckFailures:
    """Log a recognition failure once per retained session, across all paths."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[str, None] = {}

    def note(self, session_id: str, failure: CheckFailure) -> None:
        with self._lock:
            if session_id in self._seen:
                return
            self._seen[session_id] = None
            if len(self._seen) > 10_000:
                del self._seen[next(iter(self._seen))]
        logging.getLogger("petasos.session.guard").error(
            "PETASOS_GUARDRAIL_CHECK_FAILED session=%s: %s", session_id, failure.cause
        )


def unavailable_message(tool: str) -> str:
    """The refusal when a guardrail check could not run."""
    return (
        f"[BLOCKED by Petasos] Tool '{tool}' was NOT executed. "
        "The guardrail check could not run. The change was refused. "
        "Ask the operator to check the Petasos error log and retry after the check is restored."
    )


def recognize(
    tool: str,
    params: Mapping[str, object],
    *,
    protected: Iterable[str] = (),
    surface: GuardrailSurface | None = None,
    package: Iterable[str] | None = None,
    environ: Mapping[str, str] | None = None,
    cwd: str | None = None,
    also: list[GuardrailHit] | None = None,
) -> GuardrailHit | None:
    """The first guardrail change in ``params``, or ``None``.

    ``protected`` is the host's path set, used when ``surface`` does not label
    a path. A labelled path keeps its label. ``package`` defaults to the
    installed package directory. A call with a part that could not be read is
    a question when no change is found in the rest. One that ran out of
    its work budget on the way is reported as too long to inspect, and one
    that met a path the system could not work out is reported as such,
    whatever the tool.

    When ``also`` is given, the first change of each other kind is added to it, so
    that a person who allowed one kind is still asked about another in the same call.
    """
    if _program(tool) in _READ_TOOLS or tool in _READ_TOOLS:
        return None
    typed = typed_text(tool, params)
    if typed is not None:
        tool, params, cwd = "terminal", {"command": typed}, UNSEEN
    host = surface if surface is not None else GuardrailSurface()
    env = os.environ if environ is None else environ
    try:
        work = _named_folder(params, env, os.getcwd() if cwd is None else cwd)
    except _Unreadable:
        return _labelled(GuardrailHit("settings", _UNREADABLE))
    owned = _owned(protected, host, package if package is not None else package_roots())
    texts = _extract(params, owned.work, helper=_program(tool) == "delegate_task")
    owned = replace(owned, straight=not owned.work.spent and _runs_straight(texts))
    if work.startswith(UNSEEN):
        owned = replace(owned, near=folders_near(owned))
    hit = _read(tool, texts, owned, host, env, work)
    if typed is not None and hit is None and _typed_change(typed, owned, host, env, work):
        hit = GuardrailHit("settings", _UNREAD)
    if also is not None and hit is not None and hit.target not in _QUESTIONS:
        also += map(_labelled, _other_changes(hit, tool, texts, owned, host, env, work))
    return hit and _labelled(hit)


def _typed_change(
    text: str, owned: _Owned, host: GuardrailSurface, env: Mapping[str, str], work: str
) -> bool:
    """Whether typed text that no shell command reads as a change may still be one.

    It names something protected, and has keys that edit the line or is Python for
    a Python prompt.
    """
    names = (*owned.near, *map(os.path.basename, owned.roots), "hermes", "petasos")
    if not any(name.lower() in text.lower() for name in names):
        return False
    return bool(EDITS.search(text)) or (
        bool(_CALL.search(text)) and _judge_code(text, owned, host, env, work) is not None
    )


def _named_folder(params: Mapping[str, object], env: Mapping[str, str], cwd: str) -> str:
    """The folder the call says it runs in, or ``cwd`` when it names none."""
    for name in ("workdir", "cwd"):
        folder = params.get(name)
        if isinstance(folder, str) and folder.strip():
            # The last reading is the shell's own.
            return _written_paths(folder, env, cwd, hedge=False)[-1]
    return cwd


def _labelled(hit: GuardrailHit) -> GuardrailHit:
    """``hit``, with a kind of its own when it says what could not be read."""
    return replace(hit, kind=UNREAD_KIND) if hit.target in _QUESTIONS else hit


def _read(
    tool: str,
    params: _Arguments,
    owned: _Owned,
    host: GuardrailSurface,
    env: Mapping[str, str],
    work: str,
) -> GuardrailHit | None:
    """One reading of the call: its first change, else a question, else ``None``."""
    if owned.work.spent:
        return _spent_answer(tool, params, owned, host)
    try:
        hit = _first_change(tool, params, owned, host, env, work)
        moved = owned.makers or owned.others or owned.carried or owned.carried_wild
        nearest = owned.work.unfollowed
        beyond = nearest is not None and owned.work.climbs >= nearest
        if hit is None and (beyond or (moved and owned.work.left_out)):
            # A link may stand in a folder that was left out, or text read after it
            # was climbs out of it. Follow each one.
            owned.work.follow_all = True
            owned.forget()
            hit = _first_change(tool, params, owned, host, env, work)
            moved = owned.makers or owned.others or owned.carried or owned.carried_wild
        if hit is None and moved and _runs_out_of_order(params):
            # A command written before a link was made or moved may run after it.
            hit = _first_change(tool, params, owned, host, env, work)
    except RecursionError:
        # Each step into nested text has its own bound. Should one be missing,
        # this is a question too, whatever the policy for a failed check is.
        return GuardrailHit("settings", _TOO_DEEP)
    if owned.work.spent and (hit is None or hit.target in _QUESTIONS):
        # Whatever ran out of budget left text unread; that is never an allow. A
        # change the rest names outright is still told apart from it.
        return _spent_answer(tool, params, owned, host)
    hit = hit or owned.work.question
    if hit is None and owned.work.unreadable:
        # A path the system could not work out may be protected; whatever
        # reading set it aside, that is never an allow.
        return GuardrailHit("settings", _UNREADABLE)
    if hit is None and owned.sent and "upload" not in owned.found:
        return owned.sent[0]
    return hit


def _spent_answer(
    tool: str, params: _Arguments, owned: _Owned, host: GuardrailSurface
) -> GuardrailHit:
    """Keep the cheap named-command reading after a budget ends; never walk again."""
    if _program(tool) in host.command_tools or tool in host.command_tools:
        for text, _written in params.commands:
            named = named_change(text, owned, host)
            if named is not None:
                return named
    return GuardrailHit("settings", _TOO_LONG)


def _other_changes(
    hit: GuardrailHit,
    tool: str,
    params: _Arguments,
    owned: _Owned,
    host: GuardrailSurface,
    env: Mapping[str, str],
    cwd: str,
) -> list[GuardrailHit]:
    """What the call changes besides ``hit``: the first change of each other kind.

    The call is read again, passing over the kinds already found, so two kinds in one
    command are told apart too. Every reading spends what the first one left. The
    last one may end in a question, which is reported as well.
    """
    others: list[GuardrailHit] = []
    last: GuardrailHit | None = hit
    while last is not None and last.target not in _QUESTIONS:
        owned = replace(
            owned,
            work=_Work(owned.work.words, owned.work.path_chars, owned.work.until),
            found=owned.found | {last.kind},
        )
        owned.forget()
        last = _read(tool, params, owned, host, env, cwd)
        if last is not None:
            others.append(last)
    return others


def _runs_straight(params: _Arguments) -> bool:
    """Whether every command in the call runs once, in order, as it is written."""
    return not _runs_out_of_order(params) and not any(
        _FILLED_IN.search(text if isinstance(text, str) else " ".join(text))
        for text, _written in params.commands
    )


def _runs_out_of_order(params: _Arguments) -> bool:
    """Whether a loop, a function or a background job is in the call's command text."""
    return any(
        _OUT_OF_ORDER.search(text if isinstance(text, str) else " ".join(text)) is not None
        for text, _written in params.commands
    )


def _first_change(
    tool: str,
    params: _Arguments,
    owned: _Owned,
    host: GuardrailSurface,
    env: Mapping[str, str],
    work: str,
) -> GuardrailHit | None:
    if _is_code_tool(tool):
        for text, _written in params.commands:
            hit = _judge_code(
                text if isinstance(text, str) else " ".join(text), owned, host, env, work
            )
            hit = owned.work.set_aside(hit)
            if hit is not None:
                return hit
        return None
    path_hit = _path_change(tool, params, owned, env, work, host.command_tools)
    if path_hit is not None:
        return path_hit
    if _program(tool) not in host.command_tools and tool not in host.command_tools:
        return None
    windows = os.name == "nt"
    for text, written in params.commands:
        if isinstance(text, tuple):
            rules = _rules_for(owned, host)
            commands: list[tuple[_Simple, _Simple | None]] = [(_Simple(text, (), ()), None)]
            hit = _each_command(commands, owned, host, rules, env, (work,), depth=0)
            if hit is None:
                hit = _quoted_hit(commands, owned, host, rules, depth=0, plain=None)
            if hit is None:
                hit = _unread_change(
                    shlex.join(text), owned, host, rules, env, (work,), depth=0, reached=(work,)
                )
                hit = owned.work.set_aside(hit)
            if hit is not None:
                return hit
            continue
        plain = _plain_command(text, windows=windows) if written else None
        hit = _command_change(text, owned, host, env, work, plain=plain)
        if hit is not None:
            return hit
    return None


def _path_change(
    tool: str,
    params: _Arguments,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    command_tools: frozenset[str],
) -> GuardrailHit | None:
    if _program(tool) in command_tools or tool in command_tools:
        return None
    above = _program(tool) in _TREE_TOOLS
    for held in params.paths:
        for item in (held,) if isinstance(held, str) else held:
            hit = _match_path(item, owned, env, cwd, above=above, wild=True, tree=above)
            if hit is not None:
                return hit
    return None


def _plain_command(text: str, *, windows: bool) -> tuple[str, ...] | None:
    """The words of ``text`` when the whole text is one plain command, else ``None``.

    Only blanks, tabs and newlines around the text are removed. What is left
    must be words of letters, digits, ``.``, ``_`` and ``-`` separated by
    single spaces, at least two of them. The program word may instead be an
    absolute path of those characters (``/opt/hermes/bin/hermes``), and on a
    Windows host also a drive path with a separator after the colon
    (``C:\\Tools\\hermes``, ``C:/Tools/hermes``). Such a program word stands
    for its last part, compared exactly: the caller compares the result to
    whole words, so ``hermes.exe`` or ``Hermes`` is not ``hermes``. Anything
    else, a separator, quoting, expansion, a comment or a here-document
    included, gives ``None``, and so does text longer than
    ``_PLAIN_MAX_CHARS`` after trimming, which is not split.
    """
    trimmed = text.strip(" \t\n")
    if len(trimmed) > _PLAIN_MAX_CHARS:
        return None
    words = trimmed.split(" ")
    if len(words) < 2 or not all(_PLAIN_WORD.fullmatch(word) for word in words[1:]):
        return None
    program = words[0]
    if _PLAIN_WORD.fullmatch(program):
        return tuple(words)
    found = _POSIX_PROGRAM.fullmatch(program)
    if found is not None:
        return (found.group(1), *words[1:])
    found = _WINDOWS_PROGRAM.fullmatch(program) if windows else None
    if found is not None:
        return (found.group(2), *words[1:])
    return None


def _fields(
    params: Mapping[str, object], work: _Work, *, nested: bool = True
) -> Iterator[tuple[object, object]]:
    """Names in the call, with each visited field or list item paid for before use.

    Queue iterators rather than copying containers: even one wide container must
    stop when the shared budget or deadline runs out.
    """
    pending: deque[Iterator[tuple[object, object]]] = deque([iter(params.items())])
    seen = {id(params)}
    while pending and not work.spent:
        for name, value in pending.popleft():
            paid = work.spend_words(1)
            yield name, value
            if not paid:
                return
            if not nested or id(value) in seen:
                continue
            if isinstance(value, Mapping):
                pending.append(iter(value.items()))
            elif isinstance(value, (list, tuple)):
                pending.append((None, item) for item in value)
            else:
                continue
            seen.add(id(value))


def _extract(params: Mapping[str, object], work: _Work, *, helper: bool) -> _Arguments:
    """Extract selected texts once for the whole recognition."""
    commands: list[object] = []
    paths: list[object] = []
    for key, value in _fields(params, work):
        if key in _COMMAND_KEYS:
            commands.append(value)
        if not helper and key in _PATH_KEYS:
            paths.append(value)
    if helper and not work.spent:
        # A path in a helper's task is something it is told. Its own calls are judged.
        paths = [value for key, value in _fields(params, work, nested=False) if key in _PATH_KEYS]
    texts = [(text, isinstance(text, str)) for text in dict.fromkeys(_texts_in(commands, work))]
    path_texts = _texts_in(paths, work)
    if work.spent:
        # These scalar values were already reached. Keep them for the cheap
        # named-command reading; nothing more in their structures is visited.
        texts = list(dict.fromkeys([*texts, *((s, True) for s in commands if isinstance(s, str))]))
    return _Arguments(texts, path_texts)


def _texts_in(values: list[object], work: _Work) -> list[str | tuple[str, ...]]:
    """Every selected string, bounded by the same work as the reading that follows."""
    found: list[str | tuple[str, ...]] = []
    pending: deque[Iterator[object]] = deque([iter(values)])
    seen: set[int] = set()
    while pending and not work.spent:
        for value in pending.popleft():
            if not work.spend_words(1):
                return found
            if isinstance(value, str):
                found.append(value)
            elif id(value) in seen:
                continue
            elif isinstance(value, Mapping):
                pending.append(iter(value.values()))
            elif isinstance(value, (list, tuple)):
                words: list[str] = []
                children: list[object] = []
                has_text = False
                for item in value:
                    if not work.spend_words(1):
                        return found
                    if isinstance(item, str):
                        has_text = True
                        words.append(item)
                    else:
                        children.append(item)
                        if isinstance(item, (int, float)):
                            words.append(str(item))
                if has_text:
                    found.append(tuple(words))
                pending.append(iter(children))
            seen.add(id(value))
    return found
