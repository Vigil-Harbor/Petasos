# Shell command recognition, nested inspection and shared work accounting.
"""Recognize commands that change a guardrail."""

from __future__ import annotations

import os
import re
import shlex
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from petasos.guard.bounds import (
    _FOLDER_COST,
    _MAX_DEPTH,
    _MAX_QUOTE_DEPTH,
    _TOO_DEEP,
    _TOO_LONG,
    _UNREAD,
    _UNREADABLE,
)
from petasos.guard.cmd_text import not_shown
from petasos.guard.code_text import code_hit, runs_decoded
from petasos.guard.decoded import read_literals
from petasos.guard.directories import at_and_below, folders_for, followed, holding, note_climbs
from petasos.guard.environments import _without_examined, environment_hit
from petasos.guard.mutations import (
    _COPIES,
    _INTERPRETERS,
    _READERS,
    _TEXT_ONLY,
    _mutation,
    _operands,
)
from petasos.guard.native_shell import (
    _native_parse,
    _native_readings,
    _native_reads,
    _native_script,
    _native_shell,
    _NativeLimit,
    _passive_after,
    _Pipeline,
    _ps_home,
)
from petasos.guard.options import _asks_help, _readings
from petasos.guard.paths import (
    UNSEEN,
    _entered,
    _expand_path,
    _Owned,
    _unknown_folder,
    _Unreadable,
)
from petasos.guard.process_calls import _Listed
from petasos.guard.program import _code_names_path, _embedded, _strip_python_comments
from petasos.guard.rule_match import _rule_matches
from petasos.guard.shell_parse import (
    _FIND_LAUNCHES,
    _SHELLS,
    _WRAPPERS,
    _assignment,
    _c_argument,
    _find_starts,
    _heredocs,
    _parse,
    _program,
    _python_module,
    _python_selector,
    _quoted_substitutions,
    _Simple,
    _spelled,
    _strip_wrappers,
)
from petasos.guard.surface import (
    CommandRule,
    GuardrailHit,
    GuardrailSurface,
    library_rules,
)
from petasos.guard.unread import unread_hit
from petasos.guard.written import assigned_names

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping


_TRUTHY = frozenset({"1", "true", "yes", "on"})
# These programs have known meanings here even though they have no command
# rule. In particular git/npm config writes are not host settings writes.
_KNOWN_PROGRAMS = (
    _READERS
    | _TEXT_ONLY
    | _INTERPRETERS
    | _COPIES
    | _WRAPPERS
    | _SHELLS
    | {"python", "eval", "git", "npm", "npx", "pnpm", "yarn", "dd", "mv", "rm", "chmod"}
)
_BLANKS = (" ", "\t", "\n")
# These print or read what they are given, and start no program.
_PASSIVE = _READERS | _TEXT_ONLY
# ``xargs`` options that take the next word as their value.
_XARGS_VALUES = frozenset({"-E", "-I", "-J", "-L", "-P", "-R", "-S", "-a", "-d", "-n", "-s"})
_CDPATH = frozenset({"CDPATH", "CDPATH+"})
_LISTED = re.compile(r"[A-Za-z]:[\\/][^:;]*|[^:;]+")
# Where ``cd`` goes without looking in ``CDPATH``.
_FROM_HERE = re.compile(r"\.{0,2}(?:/|$)|~|[A-Za-z]:")


@dataclass(frozen=True, slots=True)
class _Rules:
    """The command rules for one text, indexed by the program each names.

    A command is compared only with its own program's rules, or with the
    rules that also match an unknown program, so the cost per command does
    not grow with the number of rules.
    """

    by_program: Mapping[str, tuple[CommandRule, ...]]
    unknown: tuple[CommandRule, ...]
    starters: frozenset[str]
    flag_programs: frozenset[str]
    # The rules that write configuration (``help_clears`` off), which the
    # reading of quoted text matches, and what may start one there.
    writers: Mapping[str, tuple[CommandRule, ...]]
    unknown_writers: tuple[CommandRule, ...]
    verbs: frozenset[str]
    invoked: frozenset[str]
    names: tuple[str, ...]


def _index(rules: tuple[CommandRule, ...], surface: GuardrailSurface) -> _Rules:
    grouped: dict[str, list[CommandRule]] = {}
    writing: dict[str, list[CommandRule]] = {}
    for rule in rules:
        grouped.setdefault(rule.words[0].casefold(), []).append(rule)
        if not rule.help_clears:
            writing.setdefault(rule.words[0].casefold(), []).append(rule)
    flag_programs = frozenset(flag.program.casefold() for flag in surface.flags)
    unknown = tuple(rule for rule in rules if rule.unknown_program and rule.tail is not None)
    unknown_writers = tuple(rule for rule in unknown if not rule.help_clears)
    verbs = frozenset(rule.words[1].casefold() for rule in unknown_writers if len(rule.words) > 1)
    invoked = set(writing)
    for program in surface.programs:
        if program.name in writing:
            invoked.update(program.aliases)
    names = invoked | verbs
    for program in surface.programs:
        if program.name in writing:
            names.update(program.modules)
    return _Rules(
        by_program={program: tuple(found) for program, found in grouped.items()},
        unknown=unknown,
        starters=frozenset(grouped) | flag_programs | _WRAPPERS | _SHELLS | {"python", "eval"},
        flag_programs=flag_programs,
        writers={program: tuple(found) for program, found in writing.items()},
        unknown_writers=unknown_writers,
        verbs=verbs,
        invoked=frozenset(name.casefold() for name in invoked),
        names=tuple(sorted(name.casefold() for name in names)),
    )


def _rules_for(owned: _Owned, surface: GuardrailSurface) -> _Rules:
    """The library's and ``surface``'s rules, indexed once for one recognition.

    One text can hold thousands of nested commands, each read through
    ``_command_change``; building the index for each would make the number of
    rules count against every one of them.
    """
    for known, rules in owned.rules:
        if known is surface:
            return rules
    every = library_rules() + surface.commands
    rules = _index(every, surface)
    owned.rules.append((surface, rules))
    return rules


def _command_change(
    text: str,
    owned: _Owned,
    surface: GuardrailSurface,
    env: Mapping[str, str],
    cwd: str,
    *,
    plain: tuple[str, ...] | None = None,
    depth: int = 0,
) -> GuardrailHit | None:
    """The first guardrail change ``text`` makes when a shell runs it.

    ``plain`` is the whole tool call's command text read as one plain
    command (see ``recognize``), or ``None``. Only a rule's ``except_exact``
    consults it. ``depth`` is how deep in other text ``text`` was found
    (see ``_MAX_DEPTH``).
    """
    rules = _rules_for(owned, surface)
    return _shell_change(
        text, owned, surface, rules, env, cwd, depth=depth, plain=plain, quoted=True
    )


def _shell_change(
    text: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    *,
    depth: int,
    plain: tuple[str, ...] | None = None,
    quoted: bool = False,
    written_out: bool = False,
    also_in: Iterable[str] = (),
) -> GuardrailHit | None:
    """Judge ``text`` as written, then without its carriage returns.

    Git Bash drops every carriage return from what it runs, so a line that
    ends in one, a backslash before one and a word with one inside all read
    there as if it were not present. A shell that keeps them gets the first
    reading. The second can only add a hit, and shares the work budgets.
    A substitution inside double quotes is one word to these readings, so
    what it runs is judged on its own, one level deeper.
    Last comes the text it puts together as it runs (see ``unread``), unless
    ``written_out`` says this text is the result of that. The text may start in
    ``cwd`` or in a folder of ``also_in``. What it runs may start in any it reaches.
    """
    owned.work.named |= assigned_names(text)
    note_climbs(text, owned.work)
    starts = tuple(dict.fromkeys((cwd, *also_in)))
    reached = dict.fromkeys(starts)
    for reading in dict.fromkeys((text, text.replace("\r", ""))):
        hit = _shell_readings(
            reading,
            owned,
            surface,
            rules,
            env,
            starts,
            depth=depth,
            plain=plain,
            quoted=quoted,
            reached=reached,
        )
        hit = owned.work.set_aside(hit)
        if hit is not None:
            return hit
        for script in dict.fromkeys(_quoted_substitutions(reading)):
            if depth > _MAX_DEPTH:
                hit = owned.work.set_aside(GuardrailHit("settings", _TOO_DEEP))
                break
            with folders_for(script, reached, owned, cwd) as folders:
                hit = _shell_change(
                    script, owned, surface, rules, env, cwd, depth=depth + 1, also_in=folders
                )
            hit = owned.work.set_aside(hit)
            if hit is not None:
                return hit
        if hit is None and not written_out:
            hit = _unread_change(
                reading, owned, surface, rules, env, starts, depth=depth, reached=reached
            )
            hit = owned.work.set_aside(hit)
        if hit is not None:
            return hit
    return None


def _unread_change(
    text: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    starts: tuple[str, ...],
    *,
    depth: int,
    reached: Iterable[str],
) -> GuardrailHit | None:
    """A change behind text that ``text`` runs and the plain reading cannot see whole.

    ``text`` starts in one of ``starts``. A script it runs may run in any folder of
    ``reached``.
    """

    def judge(script: str, level: int) -> GuardrailHit | None:
        same = level == depth

        with (
            nullcontext(starts)
            if same
            else folders_for(script, reached, owned, starts[0]) as folders
        ):
            return _shell_change(
                script,
                owned,
                surface,
                rules,
                env,
                starts[0],
                depth=level,
                quoted=True,
                written_out=same,
                also_in=folders,
            )

    every = tuple(rule for found in rules.by_program.values() for rule in found)
    return unread_hit(text, owned, surface, every, env, starts[0], depth=depth, judge=judge)


def _shell_readings(
    text: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    starts: tuple[str, ...],
    *,
    depth: int,
    plain: tuple[str, ...] | None,
    quoted: bool,
    reached: dict[str, None],
) -> GuardrailHit | None:
    """Judge each whole-text reading, each with its own directory history from ``starts``.

    The folders it goes to are added to ``reached``.

    The original reading runs first and keeps every word. The comment-aware
    reading can only add a hit, and shares the recognition's work budgets.
    When the text holds a ``\\c`` escape, a third reading decodes ``$'…'``
    as Bash 3.2 does. Identical command streams need no second judgement.
    """
    previous = None
    for comment_aware, older_bash in ((False, False), (True, False), (True, True)):
        if older_bash and "\\c" not in text:
            break
        commands = _spelled(text, comment_aware=comment_aware, older_bash=older_bash)
        if commands == previous:
            continue
        previous = commands
        hit = _each_command(
            commands, owned, surface, rules, env, starts, depth=depth, plain=plain, reached=reached
        )
        if hit is None:
            # A document's program runs in whichever directory its line reached.
            for index, directory in enumerate(reached):
                if index and not owned.work.spend_words(1):
                    return GuardrailHit("settings", _TOO_LONG)
                hit = _heredoc_hit(text, owned, surface, env, directory, depth)
                hit = owned.work.set_aside(hit)
                if hit is not None:
                    break
        if hit is None and quoted:
            hit = _quoted_hit(commands, owned, surface, rules, depth=depth, plain=plain)
            hit = owned.work.set_aside(hit)
        if hit is not None:
            return hit
        if not any(opener in text for opener in ("#", "<<", "$'", '$"', "\\\n")):
            # Without one of these, the additional parse would be identical.
            break
    return None


def _quoted_hit(
    commands: list[tuple[_Simple, _Simple | None]],
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    *,
    depth: int,
    plain: tuple[str, ...] | None,
) -> GuardrailHit | None:
    """A configuration write written as words a shell does not run as one.

    A shell does not run a quoted argument, but the text may still be run
    later (written to a script, passed to ``ssh``, kept in an alias). So the
    text of every word that holds a blank and names a writer's program or
    verb is read again as commands, and so on inside it. There, and among
    the words of the command text itself, a writer's program word, or the
    verb such a rule also matches after an unknown program (``config``),
    starts a match wherever it stands: ``printf %s hermes config edit`` is
    a change, as in the 0.5.0 guard. This reading can only add a match. The
    exact plain command a rule exempts (see ``except_exact``) stays exempt.

    Each word that may start a match costs the words after it in its
    command, spent from the recognition's one word budget, so the cost stays
    linear. A text that runs out of budget is reported as too long to
    inspect. Each level of quoting adds one to ``depth``; quoted text
    deeper than ``_MAX_QUOTE_DEPTH`` is reported as too deep.
    """
    work = owned.work
    pending = [(commands, depth)]
    while pending:
        parsed, level = pending.pop()
        exempt = plain if level == depth else None
        for command, spelled in parsed:
            for words in (command.argv,) if spelled is None else (command.argv, spelled.argv):
                for index, word in enumerate(words):
                    if words is command.argv and _names_writer(word, rules):
                        if level < _MAX_QUOTE_DEPTH:
                            pending.append((_spelled(word), level + 1))
                        elif deep := work.set_aside(GuardrailHit("settings", _TOO_DEEP)):
                            return deep
                    starts = _writer_starts(words, index, surface, rules)
                    if not starts:
                        continue
                    if not work.spend_words(len(words) - index - 1):
                        return GuardrailHit("settings", _TOO_LONG)
                    for start in starts:
                        hit = _writer_at(words, index, start, owned, surface, rules, exempt)
                        if hit is not None:
                            return hit
    return None


def _names_writer(word: str, rules: _Rules) -> bool:
    """True when ``word`` holds a blank and a writer's program, alias, module or verb."""
    if not any(blank in word for blank in _BLANKS):
        return False
    folded = word.casefold()
    return any(name in folded for name in rules.names)


def _writer_starts(
    words: tuple[str, ...], index: int, surface: GuardrailSurface, rules: _Rules
) -> tuple[str, ...]:
    """How a writer may start at ``words[index]``: ``"verb"``, ``"program"``, both or neither.

    A word that is both a verb and a writer's program is read both ways.
    """
    word = words[index]
    folded = word.casefold()
    starts = ("verb",) if folded in rules.verbs else ()
    return (*starts, "program") if _starts_program(words, index, surface, rules) else starts


def _starts_program(
    words: tuple[str, ...], index: int, surface: GuardrailSurface, rules: _Rules
) -> bool:
    word = words[index]
    # The name ``_invocation`` compares, then the program's own name.
    if word.casefold().replace("\\", "/").rsplit("/", 1)[-1] in rules.invoked:
        return True
    program = _program(word)
    if program in rules.writers:
        return True
    if program == "python":
        # Interpreter options come first; a few words are enough to find ``-m``.
        window = _invocation(words[index : index + 8], surface)
        return window[0] != word and _program(window[0]) in rules.writers
    return False


def _writer_at(
    words: tuple[str, ...],
    index: int,
    start: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    exempt: tuple[str, ...] | None,
) -> GuardrailHit | None:
    if start == "verb":
        standing: dict[str, tuple[tuple[str, ...], ...]] = {}
        for rule in rules.unknown_writers:
            if rule.except_exact and exempt == rule.except_exact:
                continue
            name = rule.words[0]
            if name not in standing:
                standing[name] = _readings((name, *words[index:]), surface)
            if any(_rule_matches(candidate, rule) for candidate in standing[name]):
                return owned.new(rule.kind, rule.label)
        return None
    prepared = _invocation(words[index:], surface)
    readings = _readings(prepared, surface)
    for rule in rules.writers.get(_program(prepared[0]), ()):
        if rule.except_exact and exempt == rule.except_exact:
            continue
        if any(_rule_matches(candidate, rule) for candidate in readings):
            return owned.new(rule.kind, rule.label)
    return None


# The longest command ``named_change`` reads.
_NAMED_WORDS = 200


def _each_command(
    commands: list[tuple[_Simple, _Simple | None]],
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    starts: tuple[str, ...],
    *,
    depth: int,
    plain: tuple[str, ...] | None = None,
    reached: dict[str, None] | None = None,
) -> GuardrailHit | None:
    """Judge commands in order. A ``cd`` moves the directory the later ones run in.

    A command's Windows-path spelling (see ``_spelled``) is checked for what
    it names, not for what it runs, so it adds no nested work. ``reached``
    collects every directory a command may have run in, beginning with ``starts``.
    """
    directories = starts
    chain: tuple[str, ...] | None = None
    scopes: list[tuple[tuple[str, ...], tuple[str, ...] | None]] = []
    piped = False
    carried = False
    # Whether a command so far may have changed the folder.
    entered = False
    for command, spelled in commands:
        # The rest of a Windows line continued with a backslash. A shell that keeps
        # carriage returns takes it for a command, and an option runs nothing.
        continued = carried and bool(command.argv) and command.argv[0].startswith("-")
        carried = bool(command.argv) and command.argv[-1].endswith("\r")
        if command.scope == "(":
            scopes.append((directories, chain))
            chain = None
            piped = False
            continue
        if command.scope == ")":
            if scopes:
                directories, chain = scopes.pop()
            piped = False
            continue
        if chain is None and command.ending in {"&&", "||"}:
            chain = directories
        moved_directories: dict[str, None] = {}
        leaves = entered
        for candidate_index, directory in enumerate(directories):
            # Candidate directories share the recognition's budget. Even commands
            # without paths cannot multiply inspection work without being charged.
            if candidate_index and not owned.work.spend_words(
                _FOLDER_COST * (len(command.argv) + 1)
            ):
                return GuardrailHit("settings", _TOO_LONG)
            hit = _one_command(
                command,
                owned,
                surface,
                rules,
                env,
                directory,
                depth=depth,
                plain=plain,
                continued=continued,
            )
            hit = owned.work.set_aside(hit)
            if hit is None and spelled is not None:
                hit = _one_command(
                    spelled,
                    owned,
                    surface,
                    rules,
                    env,
                    directory,
                    depth=depth,
                    plain=plain,
                    checks_only=True,
                )
                hit = owned.work.set_aside(hit)
            if hit is not None:
                return hit
            isolated = piped or command.ending in {"|", "&"}
            moved = (
                (directory,)
                if isolated
                else _after_cd(command, owned, env, directory, first=not entered)
            )
            if moved is None:
                return GuardrailHit("settings", _UNREADABLE)
            leaves = leaves or moved != (directory,)
            moved_directories.update(dict.fromkeys((directory, *moved)))
            if owned.work.spent:
                return GuardrailHit("settings", _TOO_LONG)
        entered = leaves
        kept = (
            followed(moved_directories, owned, starts[0])
            if len(moved_directories) > 1
            else (*moved_directories,)
        )
        directories = chain if command.ending == "&" and chain is not None else kept
        if reached is not None:
            reached.update(dict.fromkeys(kept))
        if command.ending not in {"&&", "||"}:
            chain = None
        piped = command.ending == "|"
    return None


_ENTERS = frozenset({"cd", "pushd"})
_NATIVE_ENTERS = frozenset({"chdir", "push-location", "set-location", "sl"})


def _after_cd(
    command: _Simple,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    *,
    native: bool = False,
    first: bool = False,
) -> tuple[str, ...] | None:
    """The working directory after ``command``, when it is a ``cd``.

    More than one when ``..`` leaves a link (see ``_entered``). ``cd -`` leads back to
    a folder already in the list, except when nothing moved before it (``first``):
    the folder it leads to is then an earlier call's, and not known.

    On Windows a relative directory has two readings. Git Bash's own ``cd``
    takes the shell's, and ``cd`` inside a PowerShell or cmd script
    (``native``) takes the system's. Working out the directory spends the
    recognition's path budget; the caller reports a spent budget. ``None``
    means the system could not work the directory out (see ``_Unreadable``).
    """
    argv, _assignments = _strip_wrappers(command.argv)
    enters = _ENTERS | _NATIVE_ENTERS if native else _ENTERS
    if not argv or _program(argv[0]).lower() not in enters:
        return (cwd,)
    if argv[-1] == "-" and first:
        return (cwd, UNSEEN)
    targets = _operands(argv)
    if native:
        # An option's name is a whole word there (``-Path``, ``/d``).
        targets = [w for w in argv[1:] if not w.startswith("-") and w.lower() != "/d"]
    if command.ending == "`" or (native and not targets):
        # What stands between the backticks after it gives the folder. PowerShell's
        # reading leaves out a variable that is not set.
        return (env.get("HOME") or cwd, UNSEEN)
    if not targets:
        return (env.get("HOME") or cwd,)
    if len(targets) != 1 or targets[0] == "-":
        return (cwd,)
    target = targets[0]
    bases: list[str] = []
    if not native and not _FROM_HERE.match(target):
        # A plain name is looked for in the folders ``CDPATH`` lists first.
        for value in (*owned.work.cdpath, env.get("CDPATH", "")):
            # Bash splits at each colon. A list with drive letters, or from Windows
            # with ``;``, is read as the folders it was meant to name as well.
            bases += filter(None, dict.fromkeys((*value.split(":"), *_LISTED.findall(value))))
    found: dict[str, None] = {}
    try:
        for name in (target, *(f"{base}/{target}" for base in bases)):
            if not owned.work.spend_path(len(name) + len(cwd)):
                return (cwd,)
            found.update(dict.fromkeys(_unknown_folder(name, env)))
            entered = _entered(name, env, cwd, native=native, shell=True, owned=owned)
            found.update(dict.fromkeys(entered))
        return tuple(found)
    except _Unreadable:
        owned.work.unreadable = True
        return None


def _heredoc_hit(
    text: str,
    owned: _Owned,
    surface: GuardrailSurface,
    env: Mapping[str, str],
    cwd: str,
    depth: int = 0,
) -> GuardrailHit | None:
    """Program text handed to an interpreter as a here-document.

    The body's lines were already judged as shell commands, which is what a
    shell reading the document would run. This adds the reading for Python and
    the other interpreters, where a line is not a command.

    Every program on the opening line, in its shell reading and in its
    Windows-path spelling, adds the check for its language. Each check runs
    at most once and on its own, and a hit from any of them counts: the
    Python check removes comments, so finding Python on the line must not
    take the place of the check for another interpreter. The body read as
    a program is one level deeper than ``text``. Past the limit no reader
    runs: a blank body is passed over, and any other body is left unread and
    reported as too deep to inspect.
    """
    for line, body in _heredocs(text):
        pairs = _spelled(line)
        checks: set[str] = set()
        for commands in ([s for s, _ in pairs], [d or s for s, d in pairs]):
            programs = set()
            for command in commands:
                argv, _assignments = _strip_wrappers(command.argv)
                if argv:
                    programs.add(_program(argv[0]))
            if "python" in programs:
                checks.add("python")
            if programs & _INTERPRETERS:
                checks.add("names")
        if checks and depth >= _MAX_DEPTH:
            # Nothing past the limit is read; only a body with text is left unread.
            if body.strip():
                deep = owned.work.set_aside(GuardrailHit("settings", _TOO_DEEP))
                if deep is not None:
                    return deep
            continue
        hit = None
        if "python" in checks:
            hit = _judge_code(body, owned, surface, env, cwd, depth=depth + 1)
        if hit is None and "names" in checks:
            hit = _code_names_path(body, owned, env, cwd)
            if hit is None:
                hit = code_hit(
                    body,
                    lambda script: _command_change(
                        script, owned, surface, env, cwd, depth=depth + 1
                    ),
                )
        hit = owned.work.set_aside(hit)
        if hit is not None:
            return hit
    return None


def _by_name(
    prepared: tuple[str, ...],
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    helping: bool,
    plain: tuple[str, ...] | None,
    *,
    known_program: bool = False,
) -> GuardrailHit | None:
    """The change the program, its verbs and its flags name, with no path looked at.

    Which profile a command uses comes last: it says the least about what it does.
    """
    program = _program(prepared[0])
    chosen: GuardrailHit | None = None
    if not helping:
        for flag in surface.flags:
            if program == flag.program.casefold() and _carries(prepared, flag.flag):
                hit = owned.new(flag.kind, flag.label)
                if hit is not None and hit.kind != "profile":
                    return hit
                chosen = chosen or hit
    readings = _readings(prepared, surface)
    unknown = (
        not known_program
        and program not in _KNOWN_PROGRAMS
        and _native_shell(prepared[0]) is None
        and program not in rules.by_program
        and program not in rules.flag_programs
    )
    # An unknown program word is read as each rule's own program, options and all.
    standing: dict[str, tuple[tuple[str, ...], ...]] = {}
    for command_rule in rules.unknown if unknown else rules.by_program.get(program, ()):
        if helping and command_rule.help_clears:
            continue
        if command_rule.except_exact and plain == command_rule.except_exact:
            continue
        candidates = readings
        if unknown:
            name = command_rule.words[0]
            if name not in standing:
                standing[name] = _readings((name, *prepared[1:]), surface)
            candidates = standing[name]
        if any(_rule_matches(candidate, command_rule) for candidate in candidates):
            # The first rule that matches says what the command does. A later one
            # that matches too (``config set`` after a protection switch) adds nothing.
            return owned.new(command_rule.kind, command_rule.label) or chosen
    return chosen


def named_change(
    text: str | tuple[str, ...], owned: _Owned, surface: GuardrailSurface
) -> GuardrailHit | None:
    """The first change a command of ``text`` names, read once and not into nested text.

    For a text too long to read in full. It looks at no path and spends no budget,
    and passes over a command of more than ``_NAMED_WORDS`` words.
    """
    rules = _rules_for(owned, surface)
    commands = _parse(text) if isinstance(text, str) else [_Simple(text, (), ())]
    for command in commands:
        argv = _strip_wrappers(command.argv)[0]
        if not argv or len(argv) > _NAMED_WORDS:
            continue
        prepared = _invocation(argv, surface)
        if _program(prepared[0]) not in rules.by_program:
            continue
        hit = _by_name(
            prepared, owned, surface, rules, _asks_help(prepared), None, known_program=True
        )
        if hit is not None:
            return hit
    return None


def _one_command(
    command: _Simple,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    *,
    depth: int,
    known_program: bool = False,
    plain: tuple[str, ...] | None = None,
    checks_only: bool = False,
    continued: bool = False,
) -> GuardrailHit | None:
    """The first guardrail change ``command`` makes.

    ``checks_only`` judges what the command names (its program, rules, flags,
    paths and redirects, and a command it starts) without entering a script
    or program text it carries.
    ``continued`` says it is an option left over from the line before it, which
    starts nothing.

    ``depth`` counts the steps into nested text that led here, one for each
    (see ``_MAX_DEPTH``). A command at the limit is still judged by what it
    names, and a command it starts one level further; a script it carries
    is not read, and is reported as too deep to inspect.
    """
    directories: list[str] = []
    written, assignments = _strip_wrappers(command.argv, directories=directories)
    # ``export`` and ``declare`` carry theirs as a word.
    given = (word.partition("=") for word in command.argv if word.startswith("CDPATH"))
    settings = (*command.assignments, *((name, value) for name, _sign, value in given))
    owned.work.cdpath.update((value, None) for name, value in settings if name in _CDPATH)
    shell = _native_shell(written[0]) if written else None
    if shell is not None:
        native_directories: list[str] = []
        _native_script(shell, written, directories=native_directories)
        try:
            directories.extend(_ps_home(word, env, owned.work) for word in native_directories)
        except _NativeLimit:
            return GuardrailHit("settings", _TOO_LONG)
    if written and _program(written[0]) == "git":
        try:
            directories.extend(_git_directories(written))
        except _Unreadable:
            return GuardrailHit("settings", _UNREADABLE)
    start = cwd
    folders: tuple[str, ...] = (cwd,)
    for directory in directories:
        if not directory:
            if written and _program(written[0]) == "git":
                continue
            return GuardrailHit("settings", _UNREADABLE)
        candidates: dict[str, None] = {}
        for folder in folders:
            if not owned.work.spend_path(len(directory) + len(folder)):
                return GuardrailHit("settings", _TOO_LONG)
            try:
                entered = _entered(directory, env, folder, native=shell is not None, owned=owned)
                candidates.update(dict.fromkeys(entered))
                candidates.update(dict.fromkeys(_unknown_folder(directory, env)))
            except _Unreadable:
                return GuardrailHit("settings", _UNREADABLE)
        folders = tuple(candidates)
    if any(folder != start for folder in folders):
        # The shell opens a redirect before the program changes folder.
        hit = _mutation((), command.redirects, owned, env, start)
        if hit is not None:
            return hit
    stripped = replace(command, argv=written, assignments=(*command.assignments, *assignments))
    for index, folder in enumerate(folders):
        if index and not owned.work.spend_words(_FOLDER_COST * (len(written) + 1)):
            return GuardrailHit("settings", _TOO_LONG)
        hit = _in_folder(
            stripped,
            owned,
            surface,
            rules,
            env,
            folder,
            depth=depth,
            known_program=known_program,
            plain=plain,
            checks_only=checks_only,
            continued=continued,
        )
        hit = owned.work.set_aside(hit)
        if hit is not None:
            return hit
    return None


def _in_folder(
    command: _Simple,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    *,
    depth: int,
    known_program: bool,
    plain: tuple[str, ...] | None,
    checks_only: bool,
    continued: bool,
) -> GuardrailHit | None:
    """Read the command after its wrappers from one of their possible folders."""
    written = command.argv
    if written and _program(written[0]) == "python":
        try:
            _python_selector(written)
        except ValueError:
            return GuardrailHit("settings", _UNREADABLE)
    prepared = _invocation(written, surface)
    program = _program(prepared[0]) if prepared else ""
    helping = program in {"hermes", "petasos"} and _asks_help(prepared)
    # Which profile a command uses is reported only when the command changes
    # nothing else: an approval for one must not cover ``-p work plugins disable``.
    chosen: GuardrailHit | None = None
    if not helping:
        for name, value in command.assignments:
            hit = _env_hit(name, value, owned, surface, program=program or None)
            if hit is not None and hit.kind != "profile":
                return hit
            chosen = chosen or hit
    if not prepared:
        return _mutation((), command.redirects, owned, env, cwd) or chosen
    hit = _by_name(prepared, owned, surface, rules, helping, plain, known_program=known_program)
    if hit is not None and hit.kind != "profile":
        return hit
    chosen = chosen or hit
    if helping:
        # Nothing else that changes a guardrail runs, but a redirect still writes.
        hit = _mutation((), command.redirects, owned, env, cwd)
        return hit or _as_written(written, program, owned, env, cwd) or chosen
    exported = _export_hit(prepared, owned, surface)
    if exported is not None and exported.kind != "profile":
        return exported
    chosen = chosen or exported
    acted = _without_examined(prepared)
    module = _python_module(acted) if program == "python" else None
    # The word after ``-m`` is a module name, not a file.
    acted = (acted[0], *module[1:]) if module else acted
    hit = _mutation(acted, command.redirects, owned, env, cwd)
    hit = hit or _as_written(written, program, owned, env, cwd)
    if hit is None:
        values = [value for _name, value in command.assignments]
        hit = environment_hit(written, values, owned, surface, env, cwd)
    hit = hit or chosen
    if hit is not None:
        return hit
    if checks_only or depth >= _MAX_DEPTH:
        return _at_limit(
            prepared, program, module, owned, surface, rules, env, cwd, depth, checks_only
        )
    found: GuardrailHit | None = None
    if program == "python":
        script = _c_argument(prepared)
        if script is not None:
            found = _judge_code(script, owned, surface, env, cwd, depth=depth + 1)
        if found is None and module:
            rewritten = _Simple(module, (), ())
            found = _one_command(
                rewritten, owned, surface, rules, env, cwd, depth=depth + 1, known_program=True
            )
    elif program in _SHELLS:
        script = _c_argument(prepared)
        if script is not None:
            found = _nested(script, owned, surface, rules, env, cwd, depth)
    elif program == "eval":
        found = _nested(" ".join(prepared[1:]), owned, surface, rules, env, cwd, depth)
    elif (shell := _native_shell(prepared[0])) is not None:
        script = _native_script(shell, prepared)
        if script is not None:
            found = _native(script, shell, owned, surface, rules, env, cwd, depth + 1)
    if found is not None:
        return found
    if continued:
        return None
    for launch in _launches(prepared, program):
        if launch is not prepared and not owned.work.spend_words(len(launch)):
            return GuardrailHit("settings", _TOO_LONG)
        if program == "find":
            found = _found_command(prepared, launch, owned, surface, rules, env, cwd, depth)
            if found is not None:
                return found
        found = _started(launch, owned, surface, rules, env, cwd, depth)
        if found is not None:
            return found
    return None


def _launches(argv: tuple[str, ...], program: str) -> Iterator[tuple[str, ...]]:
    """The parts of ``argv`` whose later words may start another command.

    A program that only prints or reads starts none (see ``_only_reads``),
    and neither does ``xargs`` in front of one. Each ``-exec`` of ``find``
    begins one, unless the program it names only prints or reads too
    (``-exec grep -e hermes``). The words after its end stay, since nothing
    here drops a word; they cannot loosen a match (see ``_received``). Each part
    is copied when it is asked for, so the caller can pay for one before the next.
    """
    pager = _last_pager(argv)
    if program == "find":
        for index, word in enumerate(argv[:-1]):
            if word in _FIND_LAUNCHES and not _only_reads(argv, index + 1, pager):
                yield argv[index:]
        return
    if program == "xargs":
        start = _xargs_command(argv)
        # ``-I grep grep`` puts what it reads in the program's place.
        replaced = any(
            word.removeprefix("-I").removeprefix("-J").removeprefix("--replace=") in argv[start]
            for word in argv[1:start]
            if word not in {"-I", "-J"} and start < len(argv)
        )
        if replaced or not _only_reads(argv, start, pager):
            yield argv
    elif not _only_reads(argv, 0, pager):
        yield argv


def _found_command(
    argv: tuple[str, ...],
    launch: tuple[str, ...],
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    depth: int,
) -> GuardrailHit | None:
    """The command ``find`` runs on what it finds, judged as a command of its own.

    ``launch`` is ``argv`` from its ``-exec``. ``-execdir`` runs the command
    in the folder of each file found, which is any folder below where ``find``
    starts, or the one above it for the start itself. The ones that matter are
    those a protected path stands under or can be reached from with ``..``.
    """
    end = next((i for i, word in enumerate(launch) if word in {";", "+"}), len(launch))
    child = launch[1:end]
    inner = _strip_wrappers(child)[0]
    if len(inner) != len(child):
        # ``find`` with the wrapper set aside, for the check of what it finds.
        if not owned.work.spend_words(len(argv) - len(launch)):
            return GuardrailHit("settings", _TOO_LONG)
        head = argv[: len(argv) - len(launch) + 1]
        hit = _mutation((*head, *inner, *launch[end:]), (), owned, env, cwd)
        if hit is not None:
            return hit
    folders = [cwd]
    if launch[0] in {"-execdir", "-okdir"}:
        try:
            reached = _folders_below(_find_starts(argv), owned, env, cwd)
        except _Unreadable:
            return GuardrailHit("settings", _UNREADABLE)
        below = at_and_below(reached, child)
        if below is None:
            return GuardrailHit("settings", _TOO_LONG)
        folders += below
    for folder in folders:
        if not owned.work.spend_words(len(child) + 1):
            return GuardrailHit("settings", _TOO_LONG)
        hit = _one_command(
            _Simple(child, (), ()), owned, surface, rules, env, folder, depth=depth + 1
        )
        if hit is not None:
            return hit
    return None


def _folders_below(
    starts: list[str], owned: _Owned, env: Mapping[str, str], cwd: str
) -> list[str]:
    """``starts``, the folder above each, and those below that a protected path stands under."""
    tops = [top for start in starts for top in _expand_path(start, owned, env, cwd, hedge=False)]
    held = [
        folder
        for folder in holding(owned)
        if any(folder == top or folder.startswith(top.rstrip(os.sep) + os.sep) for top in tops)
    ]
    return list(dict.fromkeys([*tops, *map(os.path.dirname, tops), *held]))


def _only_reads(argv: tuple[str, ...], start: int, pager: int) -> bool:
    """True when the program at ``start`` prints or searches, and starts nothing.

    ``ack``, ``ag`` and ``git grep`` are searches too, unless one is given a
    pager to run. Any option before ``grep`` but ``-C`` may set one. ``pager`` is
    where the last option that names one stands (see ``_last_pager``).
    """
    if start >= len(argv):
        return False
    program = _program(argv[start])
    if program in _PASSIVE:
        return True
    if program == "git":
        start += 1
        while argv[start : start + 1] == ("-C",):
            start += 2
        if argv[start : start + 1] != ("grep",):
            return False
    elif program not in {"ack", "ag"}:
        return False
    return pager <= start


def _last_pager(argv: tuple[str, ...]) -> int:
    """Where the last word that may give a search a pager stands, or -1."""
    options = ("-O", "--o", "--pager")
    return max((index for index, word in enumerate(argv) if word.startswith(options)), default=-1)


def _xargs_command(argv: tuple[str, ...]) -> int:
    """Where the command ``xargs`` starts begins in ``argv``."""
    index = 1
    while index < len(argv) and argv[index].startswith("-"):
        index += 2 if argv[index] in _XARGS_VALUES else 1
    return index


def _git_directories(argv: tuple[str, ...]) -> list[str]:
    """Git's repeated global -C options are relative to the previous one."""
    directories: list[str] = []
    index = 1
    while index < len(argv):
        word = argv[index]
        if not word.startswith("-") or word == "--":
            break
        if word == "-C":
            if index + 1 >= len(argv):
                raise _Unreadable
            directories.append(argv[index + 1])
            index += 2
        elif word.startswith("-C"):
            directories.append(word[2:])
            index += 1
        else:
            index += (
                2
                if word in {"-c", "--config-env", "--git-dir", "--work-tree", "--namespace"}
                else 1
            )
    return directories


def _as_written(
    argv: tuple[str, ...], program: str, owned: _Owned, env: Mapping[str, str], cwd: str
) -> GuardrailHit | None:
    """The operand check of ``argv``'s program word as written, when it was read as ``program``.

    A host-declared alias, path or module form is judged as the host's
    program, whose operands may be verbs and names rather than files. The
    word as written keeps its own operand check too, which can only add a
    match: ``ai.hermes.exe --version name`` names the file ``name``.
    """
    if not argv or _program(argv[0]) == program:
        return None
    module = _python_module(argv) if _program(argv[0]) == "python" else None
    return _mutation((argv[0], *module[1:]) if module else argv, (), owned, env, cwd)


def _at_limit(
    argv: tuple[str, ...],
    program: str,
    module: tuple[str, ...] | None,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    depth: int,
    checks_only: bool,
) -> GuardrailHit | None:
    """The rest of a command at the depth limit, or one judged only by what it names.

    Text this deep is not read. It is not allowed unread either: a script
    the command carries is reported as too deep, and so, past the limit, is
    a command it would start. A ``checks_only`` reading reports neither; the
    reading it accompanies has judged them.
    """
    if not checks_only and _carries_script(argv, program, module):
        return GuardrailHit("settings", _TOO_DEEP)
    for launch in _launches(argv, program):
        if launch is not argv and not owned.work.spend_words(len(launch)):
            return GuardrailHit("settings", _TOO_LONG)
        if depth > _MAX_DEPTH:
            if not checks_only and _start_indexes(launch, surface, rules) != (None, None):
                return GuardrailHit("settings", _TOO_DEEP)
            continue
        # The started command is judged one level further, without its scripts.
        hit = _started(
            launch,
            owned,
            surface,
            rules,
            env,
            cwd,
            max(depth, _MAX_DEPTH),
            checks_only=checks_only,
        )
        if hit is not None:
            return hit
    return None


def _carries_script(argv: tuple[str, ...], program: str, module: tuple[str, ...] | None) -> bool:
    """True when ``argv`` hands text to a shell, ``eval`` or Python that is read as commands."""
    if (program in _SHELLS or program == "python") and _c_argument(argv) is not None:
        return True
    if program == "python" and module:
        return True
    if program == "eval":
        return len(argv) > 1
    shell = _native_shell(argv[0])
    return shell is not None and _native_script(shell, argv) is not None


def _invocation(argv: tuple[str, ...], surface: GuardrailSurface) -> tuple[str, ...]:
    """Canonicalise only host-declared executable and Python module forms."""
    if not argv:
        return argv
    name = argv[0].replace("\\", "/").rsplit("/", 1)[-1].casefold()
    module = _python_module(argv) if _program(argv[0]) == "python" else None
    for program in surface.programs:
        if name in (program.name, *program.aliases):
            return (program.name, *argv[1:])
        if module and module[0] in program.modules:
            return (program.name, *module[1:])
    return argv


def _carries(argv: tuple[str, ...], flag: str) -> bool:
    """True when ``flag`` is a word of its own or is written ``--flag=value``."""
    glued = flag + "=" if flag.startswith("--") else None
    return any(word == flag or (glued is not None and word.startswith(glued)) for word in argv[1:])


def _started(
    argv: tuple[str, ...],
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    depth: int,
    *,
    checks_only: bool = False,
) -> GuardrailHit | None:
    """A command that this one starts, such as ``timeout 5 hermes ...``.

    The rest of the line is judged again from the first later word that is a
    program the rules name, a wrapper, a shell, ``python`` or ``eval``. That
    pass comes first, so reading PowerShell and cmd never hides a command it
    would have found. Then it is judged from the first later PowerShell or
    cmd. Each word's path is worked out once for the whole line, so the
    second pass costs little. The started command is one level deeper.
    """
    # A pass that ran out of depth is reported only when the other finds nothing.
    deep: GuardrailHit | None = None
    for index in _start_indexes(argv, surface, rules):
        if index is None:
            continue
        rest = _Simple(argv[index:], (), ())
        hit = _one_command(
            rest, owned, surface, rules, env, cwd, depth=depth + 1, checks_only=checks_only
        )
        if hit is not None and hit.target == _TOO_DEEP:
            deep = deep or hit
        elif hit is not None:
            return hit
    return deep


def _start_indexes(
    argv: tuple[str, ...], surface: GuardrailSurface, rules: _Rules
) -> tuple[int | None, int | None]:
    """Where ``_started`` starts again: the first later starter, then native shell."""
    starters = rules.starters
    first = next(
        (
            i
            for i in range(1, len(argv))
            if _program(_invocation((argv[i],), surface)[0]) in starters
        ),
        None,
    )
    native = next((i for i in range(1, len(argv)) if _native_shell(argv[i]) is not None), None)
    return first, native


def _nested(
    script: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    depth: int,
) -> GuardrailHit | None:
    """A script handed to a shell or ``eval``, one level deeper than ``depth``.

    Its commands are judged in order, and a here-document in it is read as
    the program its opening line feeds, as in the command text itself.
    """
    return _shell_change(script, owned, surface, rules, env, cwd, depth=depth + 1)


def _native(
    script: str,
    shell: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    depth: int,
) -> GuardrailHit | None:
    """A script given to PowerShell or cmd, judged command by command.

    ``depth`` is the script's own depth. A reader of that shell is judged by
    its redirects only. ``Invoke-Expression`` is PowerShell's ``eval``; the
    text it runs is one level deeper, and is reported as too deep to inspect
    past the limit. Whether every later command in a pipeline only reads is
    worked out once per pipeline, from its end.
    """
    try:
        readings = _native_readings(script, shell, owned.work)
        for at, reading in enumerate(readings):
            pipelines = _native_parse(reading, shell, env, owned.work)
            hit = _native_pipelines(pipelines, shell, owned, surface, rules, env, cwd, depth)
            if hit is None and shell == "cmd" and (at or len(readings) == 1):
                hit = _native_unread(pipelines, owned, surface, rules, env, cwd, depth)
            if hit is not None:
                return hit
    except _NativeLimit:
        return GuardrailHit("settings", _TOO_LONG)
    return None


def _native_unread(
    pipelines: list[_Pipeline],
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    depth: int,
) -> GuardrailHit | None:
    """A cmd command with a value nothing shows, read like one with an unset variable."""
    for command, _plain in (each for pipeline in pipelines for each in pipeline):
        # ``call`` runs the command after it.
        called = command.argv[:1] and command.argv[0].lower() == "call"
        words = [not_shown(word) for word in command.argv[1 if called else 0 :]]
        if all(len(pieces) == 1 for pieces in words):
            continue
        text = " ".join('"$_not_shown"'.join(map(shlex.quote, pieces)) for pieces in words)
        hit = _unread_change(text, owned, surface, rules, env, (cwd,), depth=depth, reached=(cwd,))
        hit = owned.work.set_aside(hit)
        if hit is not None:
            return hit
    return None


def _native_pipelines(
    pipelines: list[_Pipeline],
    shell: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: _Rules,
    env: Mapping[str, str],
    cwd: str,
    depth: int,
) -> GuardrailHit | None:
    """The first change one reading of such a script makes."""
    directories: tuple[str, ...] = (cwd,)
    for pipeline in pipelines:
        passive = _passive_after(shell, pipeline)
        for index, (command, plain) in enumerate(pipeline):
            moved_directories: dict[str, None] = {}
            for candidate_index, directory in enumerate(directories):
                if candidate_index and not owned.work.spend_words(
                    _FOLDER_COST * (len(command.argv) + 1)
                ):
                    return GuardrailHit("settings", _TOO_LONG)
                argv = command.argv
                if plain and _native_reads(shell, argv, passive[index + 1]):
                    hit = _mutation((), command.redirects, owned, env, directory)
                else:
                    hit = _one_command(command, owned, surface, rules, env, directory, depth=depth)
                hit = owned.work.set_aside(hit)
                evaluates = (
                    shell != "cmd"
                    and bool(argv)
                    and _program(argv[0]) in {"iex", "invoke-expression"}
                )
                if hit is None and evaluates and len(argv) > 1:
                    if depth >= _MAX_DEPTH:
                        hit = GuardrailHit("settings", _TOO_DEEP)
                    else:
                        rest = " ".join(argv[1:])
                        hit = _native(
                            rest, shell, owned, surface, rules, env, directory, depth + 1
                        )
                    hit = owned.work.set_aside(hit)
                if hit is not None:
                    return hit
                moved: tuple[str, ...] | None = (directory,)
                if shell != "cmd" or len(pipeline) == 1:
                    moved = _after_cd(command, owned, env, directory, native=True)
                if moved is None:
                    return GuardrailHit("settings", _UNREADABLE)
                moved_directories.update(dict.fromkeys((directory, *moved)))
                if owned.work.spent:
                    return GuardrailHit("settings", _TOO_LONG)
            directories = followed(moved_directories, owned, cwd)
    return None


def _env_hit(
    name: str,
    value: str,
    owned: _Owned,
    surface: GuardrailSurface,
    *,
    program: str | None = None,
    exporting: bool = False,
) -> GuardrailHit | None:
    for rule in surface.env:
        if name != rule.name:
            continue
        if rule.program is not None and not exporting and program != rule.program:
            continue
        if rule.any_value or value.strip().casefold() in _TRUTHY:
            return owned.new(rule.kind, rule.label)
    return None


def _export_hit(
    argv: tuple[str, ...], owned: _Owned, surface: GuardrailSurface
) -> GuardrailHit | None:
    if not argv or _program(argv[0]) != "export":
        return None
    chosen: GuardrailHit | None = None
    for word in argv[1:]:
        if word.startswith("-"):
            continue
        name, value, consumed = _assignment(word)
        if consumed and name is not None:
            hit = _env_hit(name, value or "", owned, surface, exporting=True)
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", word):
            hit = _env_hit(word, "", owned, surface, exporting=True)
        else:
            continue
        if hit is not None and hit.kind != "profile":
            return hit
        chosen = chosen or hit
    return chosen


def _judge_code(
    text: str,
    owned: _Owned,
    surface: GuardrailSurface,
    env: Mapping[str, str],
    cwd: str,
    *,
    depth: int = 0,
) -> GuardrailHit | None:
    """Embedded shell commands, then any protected path the program text names.

    Comments are removed first. A ``#`` outside a string starts a comment;
    one inside a string does not. See :func:`_strip_python_comments`.
    ``depth`` is the program text's own depth; a command written inside it
    is one level deeper, and is reported as too deep to inspect past the
    limit. Program text itself past the limit is not read.
    """
    if depth > _MAX_DEPTH and text.strip():
        return GuardrailHit("settings", _TOO_DEEP)
    text, texts = read_literals(text)
    for decoded in texts:
        # Any of it may be what the program runs next.
        hit = _judge_code(decoded, owned, surface, env, cwd, depth=depth + 1)
        hit = owned.work.set_aside(hit)
        if hit is not None:
            return hit
    visible = _strip_python_comments(text)
    pieces, unread = _embedded(visible, text)
    question: GuardrailHit | None = None
    for piece in pieces:
        if depth >= _MAX_DEPTH:
            question = question or GuardrailHit("settings", _TOO_DEEP)
            break
        hit = _command_change(piece, owned, surface, env, cwd, depth=depth + 1)
        if hit is None and os.name == "nt" and not isinstance(piece, _Listed):
            # Python hands a command written as one string to cmd there.
            rules = _rules_for(owned, surface)
            hit = _native(piece, "cmd", owned, surface, rules, env, cwd, depth + 1)
        if hit is not None:
            return hit
    if unread:
        # An incomplete reading of Python is reported even when none of its
        # readable commands matched. Only text read as Python is read this way.
        question = question or GuardrailHit("settings", _TOO_LONG)
    if question is None and runs_decoded(visible):
        question = GuardrailHit("settings", _UNREAD)
    question = owned.work.set_aside(question)
    return question or _code_names_path(visible, owned, env, cwd)
