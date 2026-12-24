# One module: every rule here reads the same text, its marks, and the files and aliases met so far.
"""Ask when a command runs text this reading cannot see whole.

The rest of the guard judges the words it can read. A shell can also run text
that is put together while it runs: a variable, a substitution, a pipe into a
shell, ``xargs``, a script written a moment earlier, a decoded string. This
module does not work out what such text says. It keeps one rule:

- text that can be written out exactly (a variable set to plain words, an
  ``echo`` into a shell) is written out and judged like any other command;
- otherwise, when the pieces of a guardrail command stand in the text the
  command can draw on, a person decides;
- text that is decoded, or comes from a variable nothing here sets, and is
  itself run as a command, cannot be cleared by anything here, so a person
  decides.

Every answer here can only add a match to the ones the plain reading gives.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from petasos.guard.bounds import _MAX_DEPTH, _TOO_DEEP, _TOO_LONG, _UNREAD
from petasos.guard.code_text import code_hit
from petasos.guard.decoded import encoded_command
from petasos.guard.directories import at_and_below, holding
from petasos.guard.functions import calls_written_out
from petasos.guard.listed import listed_readings
from petasos.guard.mutations import _INTERPRETERS, _READERS, _TEXT_ONLY, _mutation
from petasos.guard.native_shell import _native_script, _native_shell
from petasos.guard.options import _asks_help, _passes, _readings
from petasos.guard.paths import _match_path
from petasos.guard.rule_match import _names_plugin, _rule_matches
from petasos.guard.shell_parse import (
    _FIND_LAUNCHES,
    _SHELLS,
    _c_argument,
    _find_starts,
    _HereString,
    _parse,
    _program,
    _Simple,
    _strip_wrappers,
)
from petasos.guard.surface import GuardrailHit
from petasos.guard.written import (
    _FIRST_MARK,
    _MARK,
    _decodes,
    _decodes_text,
    _pieces,
    _piped_text,
    _printed,
    _Source,
    _Text,
    _TooManyLevels,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from petasos.guard.paths import _Owned
    from petasos.guard.surface import CommandRule, GuardrailSurface

# These run what they read from standard input as shell commands.
_FED = _SHELLS | {"at", "batch", "crontab"}
# These run a quoted argument of theirs as a shell command.
_RUNS_ARGUMENT = frozenset({"parallel", "script", "su", "trap", "watch"})
# These run what follows ``!`` in an argument.
_BANG = frozenset({"ex", "git", "gvim", "nvim", "vi", "vim", "view"})
_THIS_MACHINE = re.compile(r"(?:[^@\s]+@)?(?:localhost|127\.0\.0\.1|::1)")
# Another name for a program, made by one of these, is read as that program.
_RENAMES = frozenset({"copy", "cp", "install", "ln", "mklink", "move", "mv"})
_SCHEDULE = re.compile(r"(?m)^[ \t]*(?:@\w+|[\d*][^ \t\n]*(?:[ \t]+[^ \t\n]+){4})[ \t]+")
_PATH_SPLIT = re.compile("[\\s'\"`;|&()<>$,=\ue000-\uf8ff]+")
# Text with none of these runs nothing but the words it holds.
_SIGNS = re.compile(
    r"[$`|>!]|<<<|<\(|alias|env|-[eEr]|awk|trap|ssh|cp|mv|ln|install|copy|move|mklink|parallel|su|xargs"
)


@dataclass(slots=True)
class _Reader:
    """Looks for a guardrail command behind the parts of one text that are not known."""

    text: _Text
    owned: _Owned
    surface: GuardrailSurface
    rules: Iterable[CommandRule]
    env: Mapping[str, str]
    cwd: str
    # The plain reading, one level further in.
    judge: Callable[[str], GuardrailHit | None]
    whole: set[str] | None = None
    near: dict[str, bool] = field(default_factory=dict)
    # Each change of directory met so far. A listing without a folder is of the last.
    went: list[str] = field(default_factory=list)
    # Whether what is piped came from a group, whose commands ran one after another.
    grouped: bool = False
    # What each file written so far holds, by its last name.
    kept: dict[str, str] = field(default_factory=dict)

    def read(self, folded: str, *, level: int = 0) -> GuardrailHit | None:
        """Judge each command of ``folded`` that runs something not seen whole."""
        aware = (False, True) if "#" in folded or "<<" in folded else (False,)
        for comment_aware in aware:
            hit = self._commands(_parse(folded, comment_aware=comment_aware), level)
            if hit is not None:
                return hit
        return None

    def _commands(self, commands: list[_Simple], level: int) -> GuardrailHit | None:
        aliases: dict[str, str] = {}
        files: dict[str, str] = {}
        feeding: list[tuple[str, ...]] = []
        ran: list[tuple[str, ...]] = []
        opened: list[int] = []
        group: list[tuple[str, ...]] = []
        for command in commands:
            if command.scope == "(":
                opened.append(len(ran))
                feeding = []
                continue
            if command.scope:
                group = ran[opened.pop() :] if opened else []
                continue
            if not command.argv and command.ending == "|":
                # A group in parentheses was piped into what comes next.
                feeding, group = group, []
                self.grouped = True
                continue
            split = _split_string(command.argv)
            argv = split or _strip_wrappers(command.argv)[0]
            if argv[:1] == ("function",):
                argv = _strip_wrappers(argv[2:])[0]
            if not argv:
                feeding = []
                continue
            ran.append(argv)
            hit = self.owned.work.set_aside(self._command(argv, feeding, aliases, files, level))
            if hit is not None:
                return hit
            program = _program(argv[0])
            if program in {"cd", "chdir", "pushd"} and not _MARK.search("".join(argv)):
                self.went.append(" ".join(map(_quoted, argv)))
            if program in _RENAMES and len(argv) > 2:
                aliases[_base(argv[-1])] = argv[-2]
                if (kept := files.get(_base(argv[-2]))) is not None:
                    _add(files, argv[-1], kept)
            if program == "alias":
                for word in argv[1:]:
                    name, _, value = word.partition("=")
                    aliases[name] = value
            for target in command.redirects:
                _add(files, target, self._kept([*feeding, argv]))
            if program == "tee":
                for target in argv[1:]:
                    _add(files, target, self._kept(feeding))
            self.kept |= files
            feeding = [*feeding, argv] if command.ending == "|" else []
            self.grouped = self.grouped and bool(feeding)
        return None

    def _command(
        self,
        argv: tuple[str, ...],
        feeding: list[tuple[str, ...]],
        aliases: Mapping[str, str],
        files: Mapping[str, str],
        level: int,
    ) -> GuardrailHit | None:
        if (name := _base(argv[0])) in aliases:
            # As well as the name itself: not every shell expands an alias.
            hit = self._line((aliases[name] + " ", *argv[1:]), level)
            if hit is not None:
                return hit
        if any(blank in argv[0] for blank in " \t\n"):
            # ``env -S 'a b'``: the word is itself a command line.
            return self._line(argv, level)
        unknown = _MARK.search("\0".join(argv)) is not None
        program = _program(argv[0])
        if program in {"busybox", "toybox"} and len(argv) > 1:
            return self._command(argv[1:], feeding, aliases, files, level)
        starts = program in _FED or program in {"source", ".", "eval"}
        fed = [word for given in feeding for word in given] if starts else []
        hit = self._written_here((*argv, *fed) if starts else argv[:1], aliases, files, level)
        if hit is not None:
            return hit
        if program == "eval":
            return self._script(" ".join(argv[1:]), level) if unknown else None
        if starts:
            return self._shell(argv, feeding, level)
        if program == "xargs":
            return self._xargs(argv, feeding, level)
        if program == "find":
            if unknown and any(_MARK.search(word) for word in _find_starts(argv)):
                hit = self._found_somewhere(argv)
                if hit is not None:
                    return hit
            for index, word in enumerate(argv[:-1]):
                if word in _FIND_LAUNCHES and unknown:
                    if not self.owned.work.spend_words(len(argv) - index):
                        return GuardrailHit("settings", _TOO_LONG)
                    inner = _strip_wrappers(argv[index + 1 :])[0]
                    hit = self._command(inner, [], aliases, files, level) if inner else None
                    if hit is not None:
                        return hit
            return None
        if (native := _native_shell(argv[0])) is not None:
            if native != "cmd" and (at := _encoded_flag(argv)):
                apart = ":" not in argv[at] and at + 1 < len(argv)
                read = encoded_command(argv[at + 1]) if apart else None
                if read is None:
                    return GuardrailHit("settings", _UNREAD)
                return self.judge(f"{argv[0]} -Command {_quoted(read)}")
            script = _native_script(native, argv)
            return self._script(script, level) if script and unknown else None
        if program in _INTERPRETERS:
            for word in argv[1:]:
                hit = code_hit(word, self.judge)
                if hit is not None:
                    return hit
        if program == "parallel" and ":::" in argv:
            return self._inclusion(argv[1:])
        if program == "parallel" and feeding:
            hit = self._xargs(argv, feeding, level)
            if hit is not None:
                return hit
        if program in _RUNS_ARGUMENT:
            for word in argv[1:]:
                if " " in word:
                    hit = self._script(word, level) if _MARK.search(word) else self.judge(word)
                    if hit is not None:
                        return hit
        if program in _BANG:
            for index, word in enumerate(argv[1:]):
                before, bang, script = word.partition("!")
                if program == "git":
                    set_here = argv[index] == "-c"
                    if set_here and not before.endswith("="):
                        bang, script = "=", word.partition("=")[2]
                    elif before and not set_here:
                        continue
                if bang and " " in script:
                    hit = self._script(script, level) if unknown else self.judge(script)
                    if hit is not None:
                        return hit
        if program == "ssh":
            for index, word in enumerate(argv):
                if _THIS_MACHINE.fullmatch(word):
                    script = " ".join(argv[index + 1 :])
                    return self._script(script, level) if unknown else self.judge(script)
        if not unknown or program in _TEXT_ONLY:
            return None
        return self._unseen(argv)

    def _line(self, argv: tuple[str, ...], level: int) -> GuardrailHit | None:
        """A command whose first word is a command line of its own."""
        line = " ".join((argv[0], *map(_quoted, argv[1:])))
        return self._script(line, level) if _MARK.search(line) else self.judge(line)

    def _written_here(
        self,
        words: Iterable[str],
        aliases: Mapping[str, str],
        files: Mapping[str, str],
        level: int,
    ) -> GuardrailHit | None:
        """What a shell runs from a file an earlier command wrote.

        A file is known by its last name, however the path to it is spelled.
        A sourced script has the aliases set before it.
        """
        if not files:
            return None
        text = "\n".join(words)
        drawn = [self.text.source(mark).text or "" for mark in set(_MARK.findall(text))]
        set_here = "".join(
            f"alias {_quoted(f'{name}={line}')}\n" for name, line in aliases.items()
        )
        for name in dict.fromkeys(map(_base, _PATH_SPLIT.split("\n".join((text, *drawn))))):
            if name in files:
                script = set_here + _SCHEDULE.sub("", files[name])
                if not self.owned.work.spend_words(len(script) // 2):
                    return GuardrailHit("settings", _TOO_LONG)
                known = _MARK.search(script) is None
                hit = self.judge(script) if known else self._script(script, level)
                if hit is not None:
                    return hit
        return None

    def _script(self, script: str, level: int) -> GuardrailHit | None:
        """Text handed to a shell, some of it not known."""
        if level >= _MAX_DEPTH:
            return self._unseen((chr(_FIRST_MARK), *script.split()))
        return self.read(script, level=level + 1)

    def _shell(
        self,
        argv: tuple[str, ...],
        feeding: list[tuple[str, ...]],
        level: int,
    ) -> GuardrailHit | None:
        """A shell: a script argument, or what is piped into it."""
        script = _c_argument(argv) if _program(argv[0]) in _SHELLS else None
        if script is not None:
            hit = self._script(script, level) if _MARK.search(script) else None
            given = argv[argv.index(script) + 2 :]
            if hit is None and given and "$" in script:
                words = " ".join(map(_quoted, given))
                hit = self._line((f"set -- {words}\n{script}",), level)
            # A shell the script starts reads what is piped to this one.
            reads = any(c.argv and _program(c.argv[0]) in _FED for c in _parse(script))
            return self._piped(feeding) if hit is None and feeding and reads else hit
        for word in argv[1:]:
            hit = None
            if _MARK.fullmatch(word):
                # A process substitution or a here-string. A variable names a file.
                source = self.text.source(word)
                if source.decoded or not source.unset:
                    hit = self._unseen((word,))
            elif _MARK.search(word):
                hit = self._script(word, level) if " " in word else None
            elif " " in word:
                hit = self.judge(word)
            if hit is not None:
                return hit
        return self._piped(feeding) if feeding and not _runs_file(argv) else None

    def _listed(
        self, piped: list[tuple[str, ...]], started: tuple[str, ...]
    ) -> GuardrailHit | None:
        """The names a listing prints, handed to ``started`` where it has ``{}``.

        That is what ``find -exec`` does, so it is judged as one.
        """
        if _program(started[0]) in {"cp", "scp"} and "{}" not in started[-1]:
            # It only reads them.
            return None
        listing = _as_find(piped)
        if listing is None or not self.owned.work.spend_words(len(listing) + len(started)):
            return None
        words = [_quoted(word) for word in (*listing, "-exec", *started, ";")]
        if _program(piped[0][0]) != "find" and any(word.find("{}") > 0 for word in started):
            # ``ls`` prints bare names, so ``logs/{}`` is what stands in that folder.
            words = ["*".join(map(_quoted, word.split("{}"))) for word in started]
        if _MARK.search("".join(words)):
            return None
        return self.judge("; ".join((*self.went[-8:], " ".join(words))))

    def _through(self, feeding: list[tuple[str, ...]]) -> str | None:
        """What a pipe carries, when it starts from text written here, or ``None``."""
        return None if self.grouped else _piped_text(feeding, self.owned.work)

    def _kept(self, piped: list[tuple[str, ...]]) -> str:
        """What a file holds that a pipe was written into."""
        text = self._through(piped)
        if text is not None:
            return text
        words = "\n".join(map(_said, piped))
        if any(_decodes(argv) for argv in piped):
            return self.text.mark(_Source(words, decoded=True))
        return words

    def _piped(self, feeding: list[tuple[str, ...]]) -> GuardrailHit | None:
        """What a pipe hands to a shell."""
        if not self.owned.work.spend_words(sum(map(len, feeding))):
            return GuardrailHit("settings", _TOO_LONG)
        text = self._through(feeding)
        if text is not None:
            return self.judge(_SCHEDULE.sub("", text))
        said = [_printed(argv) for argv in feeding]
        for lines in said:
            hit = self.judge(_SCHEDULE.sub("", "\n".join(lines))) if lines else None
            if hit is not None:
                return hit
        if said[0] is not None and all(
            lines is not None or _program(argv[0]) in {"cat", "tee"}
            for argv, lines in zip(feeding, said, strict=True)
        ):
            return None
        if any(_decodes(argv) for argv in feeding) or _decodes_text(
            " | ".join(" ".join(argv) for argv in feeding)
        ):
            return GuardrailHit("settings", _UNREAD)
        words = [word for argv in feeding for word in argv]
        if feeding[0][0] in {"}", "done", "fi", "esac"}:
            # Any command of the block may have printed it.
            if _decodes_text(self.text.text):
                return GuardrailHit("settings", _UNREAD)
            words.append(chr(_FIRST_MARK))
        printed = _program(feeding[0][0]) in {"echo", "printf"}
        only = [word for word in feeding[0][1:] if not word.startswith(("-", "%"))]
        if printed and len(only) == 1 and _MARK.fullmatch(only[0]):
            return self._unseen((only[0],))
        return self._inclusion(words)

    def _xargs(
        self, argv: tuple[str, ...], feeding: list[tuple[str, ...]], level: int
    ) -> GuardrailHit | None:
        """The command ``xargs`` starts, with what is piped to it in its place."""
        index = 1
        replaced = ""
        while index < len(argv) and argv[index].startswith("-"):
            word = argv[index]
            index += 1
            if word[:2] in {"-I", "-J"}:
                replaced = word[2:] or (argv[index] if index < len(argv) else "")
                index += 0 if word[2:] else 1
            elif word in {"-i", "--replace"}:
                replaced = "{}"
            elif word.startswith("--replace="):
                replaced = word.partition("=")[2]
            elif word in {"-n", "-L", "-P", "-s", "-d", "-a", "-E", "-R", "-S"}:
                index += 1
        inner = _strip_wrappers(argv[index:])[0]
        if _program(argv[0]) == "parallel":
            # It runs one quoted word as a command line, and always knows ``{}``.
            inner = ("sh", "-c", inner[0]) if len(inner) == 1 and " " in inner[0] else inner
            replaced = "{}" if any("{}" in word for word in inner) else ""
        if not inner or _program(inner[0]) in _READERS | _TEXT_ONLY:
            return None
        given = tuple(word.replace(replaced, "{}") for word in inner) if replaced else inner
        hit = self._listed(feeding, given if replaced else (*inner, "{}"))
        if hit is not None:
            return hit
        text = self._through(feeding)
        said = None if text is None else text.split("\n")
        if said is None:
            words = [word for fed in feeding for word in fed]
            # ``xargs hermes < x`` and ``xargs -a x hermes``.
            words += [word for word in argv if _base(word) in self.kept]
            decodes = any(_decodes(fed) for fed in feeding)
            source = _Source("\n".join(words), decoded=decodes, outside=True)
            said = [self.text.mark(source)]
            # The name after ``<`` is among the words. What it holds stands there.
            inner = (inner[0], *(said[0] if _base(w) in self.kept else w for w in inner[1:]))
        for line in said:
            if not self.owned.work.spend_words(len(inner) + 1):
                return GuardrailHit("settings", _TOO_LONG)
            if replaced and any(replaced in word for word in inner):
                started = tuple(word.replace(replaced, line) for word in inner)
            else:
                started = (*inner, *line.split())
            if _MARK.search("\0".join(started)):
                hit = self._command(started, [], {}, {}, level)
            else:
                hit = self.judge(" ".join(_quoted(word) for word in started))
            hit = self.owned.work.set_aside(hit)
            if hit is not None:
                return hit
        return None

    def _found_somewhere(self, argv: tuple[str, ...]) -> GuardrailHit | None:
        """What ``-execdir`` runs when nothing shows where ``find`` starts.

        It may be any folder, so the command is tried in those a protected path
        stands under. One that changes such a path there is asked about.
        """
        for index, word in enumerate(argv):
            if word not in {"-execdir", "-okdir"}:
                continue
            rest = argv[index + 1 :]
            child = rest[: next((i for i, each in enumerate(rest) if each in {";", "+"}), None)]
            folders = at_and_below(holding(self.owned), child)
            if folders is None or not self.owned.work.spend_words(len(folders) * len(child)):
                return GuardrailHit("settings", _TOO_LONG)
            line = " ".join(map(_quoted, child))
            if self.judge("\n".join(f"(cd {_quoted(place)} && {line})" for place in folders)):
                return GuardrailHit("settings", _UNREAD)
        return None

    def _unseen(self, argv: tuple[str, ...]) -> GuardrailHit | None:
        """A command with a part that is not known."""
        first, rest = argv[0], argv[1:]
        sources = [self.text.source(mark) for mark in set(_MARK.findall("\0".join(argv)))]
        base = first.replace("\\", "/").rsplit("/", 1)[-1]
        if _MARK.search(base) is None:
            return self._known_program(argv, sources)
        lead = [self.text.source(mark) for mark in _MARK.findall(first)]
        if any(source.decoded for source in lead):
            return GuardrailHit("settings", _UNREAD)
        if not rest and len(lead) == 1 and first == _MARK.findall(first)[0]:
            hit = self.judge(lead[0].said) if lead[0].said is not None else None
            if hit is not None:
                return hit
        if not rest and any(source.unset for source in lead) and _MARK.fullmatch(base):
            return GuardrailHit("settings", _UNREAD)
        if any(_MARK.search(word) for word in rest):
            return self._inclusion(argv)
        if not rest:
            return self._inclusion(argv)
        return self._unknown_program(lead, rest)

    def _unknown_program(self, lead: list[_Source], rest: tuple[str, ...]) -> GuardrailHit | None:
        """Only the program word is not known, so its arguments are read exactly."""
        if rest[0] == "-m" and len(rest) > 1:
            names = {self._canonical(rest[1])}
            anything = False
            rest = rest[2:]
        else:
            names = self._words(lead)
            anything = any(source.unset for source in lead)
        for rule in self.rules:
            program = rule.words[0].casefold()
            named = rule.name is not None or rule.tail is not None
            if program not in names and not (anything and named):
                continue
            for reading in _readings((program, *rest), self.surface):
                if _rule_matches(reading, rule) and (new := self.owned.new(rule.kind, rule.label)):
                    return new
        for flag in self.surface.flags:
            if (
                flag.program.casefold() in names
                and flag.flag in rest
                and (new := self.owned.new(flag.kind, flag.label))
            ):
                return new
        for source in lead:
            hit = self._protected(source)
            if hit is not None:
                return hit
        return None

    def _known_program(self, argv: tuple[str, ...], sources: list[_Source]) -> GuardrailHit | None:
        """The program is known and an argument is not."""
        program = self._canonical(argv[0])
        found = self._words(sources) | _pieces("\n".join(argv)) | {program}
        unset = any(source.unset or source.decoded or source.outside for source in sources)
        for source in sources:
            commands = [command.argv for command in _parse(source.text or "") if command.argv]
            marked = tuple(_MARK.sub("{}", word) for word in argv)
            acted = self._listed(commands, marked) if program not in _READERS else None
            if acted is not None:
                return acted
        helping = program in {"hermes", "petasos"} and _asks_help(argv)
        for rule in self.rules:
            if rule.words[0].casefold() != program or (helping and rule.help_clears):
                continue
            if _passes(argv, rule.unless_flags) or not self._could_be(rule, argv, program):
                continue
            hit = self._fits(rule, found)
            if not hit and unset and not rule.help_clears:
                # A command that writes the settings, on a target nothing here names.
                target = rule.name or rule.tail or ""
                filled = tuple(_MARK.sub("", word) or target for word in argv[1:])
                hit = bool(target) and any(
                    _rule_matches(reading, rule)
                    for reading in _readings((program, *filled), self.surface)
                )
            if hit and (new := self.owned.new(rule.kind, rule.label)):
                return new
        if helping:
            return None
        for flag in self.surface.flags:
            if (
                flag.program.casefold() == program
                and flag.flag.casefold() in found
                and (new := self.owned.new(flag.kind, flag.label))
            ):
                return new
        if any(re.search(r"[/\\]" + _MARK.pattern, word) for word in argv):
            # A name not known, in a folder that is, may be any name there.
            anywhere = tuple(_MARK.sub("*", word) for word in argv)
            acted = _mutation(anywhere, (), self.owned, self.env, self.cwd)
            if acted is not None:
                return acted
        for source in sources:
            for path in self._paths(source):
                if not self.owned.work.spend_words(len(argv)):
                    return GuardrailHit("settings", _TOO_LONG)
                written = tuple(path.join(_MARK.split(word)) for word in argv)
                acted = _mutation(written, (), self.owned, self.env, self.cwd)
                if acted is not None:
                    return acted
        return None

    def _could_be(self, rule: CommandRule, argv: tuple[str, ...], program: str) -> bool:
        """Whether the part not known may be, or hold, the verbs of ``rule``.

        A verb written out decides: ``hermes chat -q "$text"`` is a chat,
        whatever the text says. What comes before it may still hold more than
        one word (``hermes -p $x chat``), and then its own words count.
        """
        if rule.kind == "package":
            return True
        for reading in _readings((program, *argv[1:]), self.surface):
            for at, verb in enumerate(rule.words[1:], start=1):
                word = reading[at] if at < len(reading) else ""
                if _MARK.search(word):
                    return True
                if word.casefold() == verb.casefold():
                    continue
                before = argv[: argv.index(word)] if word in argv else argv
                marks = set(_MARK.findall("\0".join(before)))
                known = [source for source in map(self.text.source, marks) if source.text]
                held = self._words(known)
                if held and all(verb.casefold() in held for verb in rule.words[at:]):
                    return True
                break
            else:
                return True
        return False

    def _inclusion(self, words: Iterable[str]) -> GuardrailHit | None:
        """A guardrail command whose every piece stands in what ``words`` can draw on."""
        text = "\n".join(words)
        sources = [_Source(text), *(self.text.source(mark) for mark in set(_MARK.findall(text)))]
        found = self._words(sources)
        for rule in self.rules:
            if self._fits(rule, found) and (new := self.owned.new(rule.kind, rule.label)):
                return new
        for flag in self.surface.flags:
            if (
                flag.program.casefold() in found
                and flag.flag.casefold() in found
                and (new := self.owned.new(flag.kind, flag.label))
            ):
                return new
        for source in sources:
            hit = self._protected(source)
            if hit is not None:
                return hit
        return None

    def _fits(self, rule: CommandRule, found: set[str]) -> bool:
        if rule.no_positionals or not all(word.casefold() in found for word in rule.words):
            return False
        if rule.requires_flag is not None and rule.requires_flag.casefold() not in found:
            return False
        if rule.one_of and found.isdisjoint(item.casefold() for item in rule.one_of):
            return False
        if rule.tail is not None:
            tail = rule.tail.casefold()
            return any(word == tail or word.startswith(tail + ".") for word in found)
        if rule.name is None or rule.bare:
            return True
        distribution = rule.kind == "package"
        return any(_names_plugin(word, rule.name, distribution=distribution) for word in found)

    def _words(self, sources: Iterable[_Source]) -> set[str]:
        found: set[str] = set()
        for source in sources:
            found |= self._everything() if source.text is None else _pieces(source.text)
            if self.kept and source.text is not None:
                # What a file holds that this command wrote and now reads.
                for name in set(map(_base, _PATH_SPLIT.split(source.text))) & self.kept.keys():
                    self.owned.work.spend_words(len(self.kept[name]) // 8)
                    found |= _pieces(self.kept[name])
        for program in self.surface.programs:
            if not found.isdisjoint(
                name.casefold() for name in (*program.aliases, *program.modules)
            ):
                found.add(program.name)
        return found

    def _everything(self) -> set[str]:
        if self.whole is None:
            self.whole = _pieces(self.text.text)
        return self.whole

    def _canonical(self, word: str) -> str:
        name = _program(word)
        for program in self.surface.programs:
            if name in program.aliases or word in program.modules:
                return program.name
        return name

    def _paths(self, source: _Source) -> list[str]:
        """The protected paths written in ``source``, or folders that hold one."""
        text = self.text.text if source.text is None else source.text
        return [word for word in dict.fromkeys(_PATH_SPLIT.split(text)) if self._is_near(word)]

    def _is_near(self, word: str) -> bool:
        if not any(char in word for char in "/\\~*?"):
            return False
        if word not in self.near:
            folded = word.casefold()
            ends = {
                re.split(r"[/\\]", path)[-1].casefold()
                for path in (*self.owned.paths, *self.owned.roots)
            }
            self.near[word] = (
                any(end in folded for end in ends) or any(char in word for char in "*?")
            ) and _match_path(word, self.owned, self.env, self.cwd, above=True) is not None
        return self.near[word]

    def _protected(self, source: _Source) -> GuardrailHit | None:
        for path in self._paths(source):
            return _match_path(path, self.owned, self.env, self.cwd, above=True)
        return None


def _as_find(piped: list[tuple[str, ...]]) -> tuple[str, ...] | None:
    """The ``find`` that prints what a listing in front of a pipe does, or ``None``.

    A plain ``grep`` behind it is a filter by name. Any other command between
    may leave out names and is not counted on to.
    """
    if not piped or (program := _program(piped[0][0])) not in {"find", "ls", "dir"}:
        return None
    listing = piped[0]
    if program != "find":
        folders = [word for word in listing[1:] if not word.startswith("-")] or ["."]
        spread = any(char in folder for folder in folders for char in "*?[")
        depth = ("-maxdepth", "1") if spread else ("-mindepth", "1", "-maxdepth", "1")
        listing = ("find", *folders, *depth)
    for argv in piped[1:]:
        if _program(argv[0]) == "grep" and len(argv) == 2:
            name = argv[1].replace("\\.", ".").strip("^$")
            if re.fullmatch(r"[\w.-]+", name):
                listing = (*listing, "-name", f"*{name}*")
    return listing


def _runs_file(argv: tuple[str, ...]) -> bool:
    """True when a shell is given a script file, so what is piped to it is only read as data."""
    if _program(argv[0]) not in _SHELLS | {"source", "."}:
        return False
    words = iter(argv[1:])
    for word in words:
        if isinstance(word, _HereString) or not word or word.isdigit():
            # A number is the descriptor in front of a redirect (``bash 2>&1``).
            continue
        if word in {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}:
            next(words, None)
        elif word[:1] in {"-", "+"}:
            if word[1:2] != "-" and "s" in word:
                return False
        else:
            return _MARK.search(word) is None and not word.startswith(("/dev/", "/proc/", "&"))
    return False


def _base(word: str) -> str:
    """The last name in a path, which is how a file written here is known."""
    return re.split(r"[/\\]", word.rstrip("/\\"))[-1]


def _said(argv: tuple[str, ...]) -> str:
    """What a command prints, or its words when that is not certain."""
    said = _printed(argv)
    return "\n".join(said) if said is not None else " ".join(argv[1:])


def _add(files: dict[str, str], target: str, text: str) -> None:
    """Keep ``text`` as part of ``target``. What it held before stays, as after ``>>``."""
    name = _base(target)
    if not name or name.isdigit() or target.startswith("/dev/"):
        return
    files[name] = f"{files[name]}\n{text}" if name in files else text


def _quoted(word: str) -> str:
    return "'" + word.replace("'", "'\\''") + "'"


def _split_string(argv: tuple[str, ...]) -> tuple[str, ...]:
    """The command line in ``env -S 'a b'``, as one word, and the words after it."""
    if not argv or _program(argv[0]) != "env":
        return ()
    for index, word in enumerate(argv[1:], start=1):
        if not word.startswith("-"):
            return ()
        for flag in ("--split-string=", "--split-string", "-S", "-vS"):
            if word.startswith(flag):
                glued = word[len(flag) :]
                rest = argv[index + 1 :] if glued else argv[index + 2 :]
                line = glued or "".join(argv[index + 1 : index + 2])
                return (line + " ", *rest)
    return ()


def _encoded_flag(argv: tuple[str, ...]) -> int:
    """Where PowerShell is given ``-EncodedCommand`` or a prefix of it, or 0."""
    for index, word in enumerate(argv[1:], start=1):
        key = word[1:].casefold().partition(":")[0]
        if word[:1] in {"-", "/"} and key and ("encodedcommand".startswith(key) or key == "ec"):
            return index
        if word[:1] in {"-", "/"} and key and "command".startswith(key):
            return 0
    return 0


def _may_reach(word: str, owned: _Owned, env: Mapping[str, str], cwd: str) -> bool:
    """Whether ``word`` can be a protected path, a folder above one, or a part of its name."""
    plain = re.sub(r"""['"]""", "", word)
    if not plain or any(char in plain for char in "$`%{"):
        return True
    name = plain.replace("\\", "/").replace(":", "").strip("./").casefold()
    places = [
        place.replace("\\", "/").replace(":", "").casefold()
        for place in (*owned.paths, *owned.roots, *owned.spelled)
    ]
    if any(name in place for place in places):
        return True
    if any(char in name for char in "*?["):
        # Where it is used from is not known, so it counts by its names.
        held = {part for place in places for part in place.split("/")}
        if all(fnmatch.filter(held, part) for part in name.split("/")):
            return True
    return _match_path(plain, owned, env, cwd, tree=True) is not None


def reaching(
    text: str, owned: _Owned, env: Mapping[str, str], cwd: str
) -> Callable[[Iterable[str]], list[str]]:
    """What keeps the words of a list in ``text`` that can reach something protected."""
    steps_out = ".." in text

    def pick(words: Iterable[str]) -> list[str]:
        kept: dict[str, None] = {}
        depths: set[int] = set()
        for word in words:
            deep = len(re.findall(r"[/\\]+", word))
            # ``$d/..`` steps out of any folder. Relative ones as deep lead to the same place.
            out = steps_out and (word.strip("'\"")[:1] in {"/", "~"} or deep not in depths)
            if out or _may_reach(word, owned, env, cwd):
                kept[word] = None
                depths.add(deep)
        return list(kept)

    return pick


def unread_hit(
    text: str,
    owned: _Owned,
    surface: GuardrailSurface,
    rules: Iterable[CommandRule],
    env: Mapping[str, str],
    cwd: str,
    *,
    depth: int,
    judge: Callable[[str, int], GuardrailHit | None],
) -> GuardrailHit | None:
    """A guardrail change behind text that ``text`` puts together as it runs.

    ``judge`` is the plain reading. It is given text written out in full, at
    the depth it is given.
    """
    if _SIGNS.search(text) is None:
        return None
    work = owned.work
    called = calls_written_out(text)
    if called is not None:
        hit = work.set_aside(judge(called, depth))
        hit = hit or unread_hit(called, owned, surface, rules, env, cwd, depth=depth, judge=judge)
        if hit is not None:
            return hit
    read = _Text(_MARK.sub("", text), work, given=called is not None)
    try:
        latest = read.written_out(latest=True)
        read.settled = True
        folded = read.written_out(latest=False)
    except _TooManyLevels:
        return GuardrailHit("settings", _TOO_DEEP)
    if work.spent:
        return GuardrailHit("settings", _TOO_LONG)
    if latest != read.text:
        hit = judge(latest, depth)
        if hit is not None:
            return hit

    try:
        for source in dict.fromkeys((read.text, latest)):
            for listed in listed_readings(source, reaching(text, owned, env, cwd)):
                work.listed -= 1
                if work.listed < 0:
                    return GuardrailHit("settings", _TOO_LONG)
                hit = work.set_aside(judge(listed, depth)) or unread_hit(
                    listed, owned, surface, rules, env, cwd, depth=depth, judge=judge
                )
                if hit is not None:
                    return hit
    except _TooManyLevels:
        return GuardrailHit("settings", _TOO_DEEP)

    def deeper(script: str) -> GuardrailHit | None:
        if depth < _MAX_DEPTH:
            return judge(script, depth + 1)
        reader.whole = None
        return GuardrailHit("settings", _TOO_DEEP) if reader._inclusion((script,)) else None

    reader = _Reader(read, owned, surface, rules, env, cwd, deeper)
    return reader.read(folded)
