# One table decides what each program does to its paths; the readers of it stay beside it.
"""Recognize shell writes and distinguish plain readers."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import replace
from fnmatch import fnmatchcase
from functools import partial
from itertools import chain, pairwise
from typing import TYPE_CHECKING

from petasos.guard.bounds import _UNREAD, _UNREADABLE
from petasos.guard.credentials import _without_sent
from petasos.guard.paths import (
    _GLOB,
    _BraceLimit,
    _holds_home,
    _is_folder,
    _is_root,
    _links_carried,
    _match_path,
    _names_made_link,
    _note_born,
    _note_carried,
    _note_gone,
    _note_link,
    _Owned,
    _surely_folder,
    _Unreadable,
)
from petasos.guard.program import _code_names_path
from petasos.guard.shell_parse import _Input, _program, _strip_wrappers
from petasos.guard.surface import GuardrailHit

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from petasos.guard.paths import _Links


# A shell program is a reader only when it is used as one. Anything else that
# names a protected path fails closed and asks. ``rg`` is included as a grep.
_READERS = frozenset(
    {
        "[",
        "b2sum",
        "bzgrep",
        "cat",
        "cd",
        "cksum",
        "cmp",
        "diff",
        "du",
        "egrep",
        "fgrep",
        "file",
        "find",
        "grep",
        "head",
        "jq",
        "less",
        "ls",
        "md5",
        "md5sum",
        "more",
        "popd",
        "pushd",
        "readlink",
        "realpath",
        "rg",
        "rgrep",
        "sha1sum",
        "sha224sum",
        "sha256sum",
        "sha384sum",
        "sha512sum",
        "shasum",
        "stat",
        "sum",
        "tail",
        "test",
        "tree",
        "wc",
        "xzgrep",
        "yq",
        "zegrep",
        "zfgrep",
        "zgrep",
    }
)
_IN_PLACE = frozenset({"-i", "--in-place", "--inplace"})
# What ``find`` writes its listing to, and what starts a command it runs.
_FIND_FILES = frozenset({"-fls", "-fprint", "-fprint0", "-fprintf"})
_FIND_STARTS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIND_WRITES = _FIND_FILES | _FIND_STARTS | {"-delete"}
# Last positional is the path written, unless ``-t`` names it. A protected
# source with an unprotected destination is a read. ``install`` and ``ln``
# have that same shape. ``rsync --remove-source-files`` deletes the source.
_COPIES = frozenset({"cp", "install", "ln", "rsync", "scp"})
# Their words are verbs and names, and the forms that change a guardrail are
# listed as rules. Only a word written as a path is read as one.
_VERB_PROGRAMS = frozenset({"hermes", "petasos", "pip", "uv"})
# An argument is program text, so a protected path anywhere inside it counts.
_INTERPRETERS = frozenset(
    {
        "awk",
        "bun",
        "deno",
        "gawk",
        "lua",
        "mawk",
        "node",
        "nodejs",
        "osascript",
        "perl",
        "php",
        "ruby",
        "sed",
    }
)
# Where ``cp`` is the GNU one.
_GNU = frozenset({"linux", "win32"})
_COPY_TARGETS = frozenset({"cp", "mv", "install", "ln"})
# Their ``-p`` names the interpreter to use.
_PYTHON_RUNNERS = frozenset({"pip", "pipx", "tox", "uv", "uvx", "virtualenv"})
# Programs that run the command written after their options.
_LAUNCHERS = frozenset(
    {"gdb", "hyperfine", "ionice", "ltrace", "parallel", "strace", "taskset", "valgrind"}
    | {"watch", "xargs"}
)
_COPY_SHORT_VALUES = {"cp": "St", "mv": "St", "install": "gmoSt", "ln": "St", "rsync": "BefMT"}
# Programs that take a directory with everything beneath it. ``rm``, ``find``
# and the copies are read by their options (see ``_takes_whole``, ``_copy_hit``).
_WHOLE = frozenset(
    {
        "attrib",
        "chattr",
        "chgrp",
        "chmod",
        "chown",
        "del",
        "erase",
        "gio",
        "icacls",
        "mi",
        "mount",
        "move",
        "move-item",
        "rd",
        "remove-item",
        "ren",
        "rename",
        "rename-item",
        "ri",
        "rimraf",
        "rmdir",
        "rni",
        "setfacl",
        "srm",
        "takeown",
        "trash",
        "trash-put",
    }
)
_GIO_READS = frozenset({"cat", "help", "info", "list", "monitor", "open", "tree", "version"})
_MOVE_SOURCES = frozenset({"-path", "-literalpath"})
_MOVE_SWITCHES = frozenset({"-force", "-passthru", "/y", "/-y"})
_FIND_NAMES = frozenset({"name", "iname", "path", "ipath", "wholename", "regex", "iregex"})
# PowerShell read cmdlets. A write cmdlet in the same command is not a read.
_PS_READS = frozenset(
    {
        "gc",
        "gci",
        "get-childitem",
        "get-content",
        "get-filehash",
        "get-item",
        "gi",
        "resolve-path",
        "select-string",
        "sls",
        "test-path",
    }
)
_PS_WRITES = frozenset(
    {
        "ac",
        "add-content",
        "clear-content",
        "clc",
        "copy-item",
        "del",
        "erase",
        "move-item",
        "new-item",
        "out-file",
        "rd",
        "remove-item",
        "rename-item",
        "ri",
        "rmdir",
        "sc",
        "set-content",
        "set-item",
    }
)
# The forms of ``find`` that are known to only read (see ``_find_prints``). The
# programs have no option that writes a file, so their options need no reading.
_FIND_PLAIN = frozenset(
    {"!", "(", ")", "-H", "-L", "-P", "-a", "-and", "-empty", "-not", "-o", "-or", "-print"}
) | {"-print0", "-prune"}
_FIND_VALUES = frozenset(
    {"-iname", "-ipath", "-maxdepth", "-mindepth", "-mmin", "-mtime", "-name", "-newer", "-path"}
) | {"-size", "-type"}
_PRINTERS = frozenset(
    {"basename", "cat", "dirname", "echo", "egrep", "fgrep", "grep", "head", "ls", "md5sum"}
) | {"sha1sum", "sha256sum", "sha512sum", "stat", "tail", "wc"}
_SED_FLAGS = re.compile(r"-[nEr]*e?|--quiet|--silent")
_SED_PICKS = re.compile(r"(?:[0-9]+(?:,[0-9]+)?|/[A-Za-z0-9 _.-]*/)?!?[pdq=]")
# Short options of ``cp -r`` and ``mv`` that do not change where a folder lands.
_PLAIN_COPY = re.compile(r"-[Raprfivnu]+")
_PLAIN_REMOVE = re.compile(r"-[rRfivdI]+")
# Programs that take away what they name.
_REMOVES = frozenset({"del", "erase", "rd", "remove-item", "ri", "rm", "rmdir", "unlink"})
_MORE = re.compile(r"[*?\[{$`]")
_NAME_END = re.compile(r"[=<>!~\[;@\s]")


def _mutation(
    argv: tuple[str, ...],
    redirects: tuple[str, ...],
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
) -> GuardrailHit | None:
    """A protected path this command acts on, unless the program only reads it.

    The command word itself is never a path the command acts on.
    """
    for target in redirects:
        hit = _match_path(target, owned, env, cwd, wild=True)
        if hit is not None:
            return hit
    if not argv:
        return None
    unsent = _without_sent(argv)
    kept = tuple(word for word in unsent if not isinstance(word, _Input))
    if len(kept) == len(argv):
        return _acts_on(argv, owned, env, cwd)
    # A file that is sent counts whatever kind of change was found before.
    hit = _acts_on(argv, replace(owned, found=frozenset(), seen={}), env, cwd)
    if hit is None:
        return None
    # The rest of the call may still change something, which comes first.
    owned.read.append(replace(hit, kind="upload", sent=True) if len(unsent) < len(argv) else hit)
    return _acts_on(kept, owned, env, cwd) if kept else None


def _acts_on(
    argv: tuple[str, ...], owned: _Owned, env: Mapping[str, str], cwd: str
) -> GuardrailHit | None:
    program = _program(argv[0])
    if program in _TEXT_ONLY or _powershell_reads(program, argv):
        return None
    if program == "dd":
        return _dd_hit(argv, owned, env, cwd)
    if program in _COPIES or program == "mv":
        return _copy_hit(argv, owned, env, cwd, moves=program == "mv")
    if _reads(program, argv) or (owned.straight and _find_prints(argv)):
        return None
    words = _operands(argv)
    if program in _VERB_PROGRAMS:
        words = [word for word in words if _written_as_path(word)]
    untouched = _untouched(program, argv)
    whole = _takes_whole(program, argv)
    left, landing = _left_in_place(program, argv) if whole else (frozenset[str](), None)
    if landing is not None:
        hit = _match_path(landing, owned, env, cwd, above=True, hedge=False, tree=True)
        if hit is not None:
            return hit
    if program in _REMOVES or program == "mkdir":
        note = _note_born if program == "mkdir" else _note_gone
        try:
            for word in words:
                note(owned, word, env, cwd)
        except _Unreadable:
            return GuardrailHit("settings", _UNREADABLE)
    unsure = False
    plainly = owned.straight and _removes_plainly(argv)
    for word in words:
        links: _Links = "ignored" if word in untouched else "replaced"
        if plainly and _plain_name(word):
            links = "removed"
        tree = (
            whole
            and word not in left
            and not (program == "rm" and _above_home(word, owned, env, cwd))
        )
        # Removing a link this call made leaves what it leads to alone.
        made = program not in {"rm", "unlink"} or not _names_made_link(word, owned, env, cwd)
        unlinks = program in {"rm", "unlink"} and _plain_name(word)
        match = partial(
            _match_path,
            word,
            env=env,
            cwd=cwd,
            above=True,
            links=links,
            made=made,
            tree=tree,
            unlinks=unlinks,
        )
        hit = match(owned=owned)
        if hit is not None and owned.near and not tree and not _written_as_path(word):
            # In a folder that is not known, a plain word may be no path at all.
            hit = match(owned=replace(owned, near={}, seen={}))
            unsure = unsure or hit is None
        if hit is not None:
            return hit
    pair = _moved_into(program, argv)
    if pair is not None:
        return _note_links(argv, pair[1], [pair[0]], None, owned, env, cwd)
    if program in _INTERPRETERS:
        for word in argv[1:]:
            hit = _code_names_path(word, owned, env, cwd)
            if hit is not None:
                return hit
    return GuardrailHit("settings", _UNREAD) if unsure else None


def _plain_name(word: str) -> bool:
    """A path with no wildcard, brace, variable or slash at its end that could name more."""
    return not word.endswith(("/", "\\", ".")) and not _MORE.search(word)


def _removes_plainly(argv: tuple[str, ...]) -> bool:
    """``rm`` or ``unlink`` in a form read whole: every flag is known."""
    return argv[0] in {"rm", "unlink"} and all(
        _PLAIN_REMOVE.fullmatch(word) for word in argv[1:] if word.startswith("-")
    )


def _takes_whole(program: str, argv: tuple[str, ...]) -> bool:
    """Whether ``argv`` moves, removes or locks a directory with all it holds.

    A ``find`` that names what it removes (``-name '*.pyc'``) takes only that.
    """
    if program == "rm":
        flags = [word for word in argv[1:] if word.startswith("-")]
        return any(
            word.startswith("--r") if word.startswith("--") else not {"r", "R"}.isdisjoint(word)
            for word in flags
        )
    if program == "gio":
        return argv[1:2] != () and argv[1].lower() not in _GIO_READS
    if program != "find":
        return program in _WHOLE
    if any(word.lstrip("-") in _FIND_NAMES for word in argv if word.startswith("-")):
        return False
    started = {_program(command[0]) for command, _ended in _find_commands(argv) if command}
    return "-delete" in argv or not started.isdisjoint(_WHOLE | {"rm", "mv"})


def _left_in_place(program: str, argv: tuple[str, ...]) -> tuple[frozenset[str], str | None]:
    """Words a program in ``_WHOLE`` names without taking the folder away.

    These are the file whose mode is copied (``--reference``) and the folder
    something is moved into. The second value is where the moved thing lands.
    A line that could be read another way leaves nothing out, and neither does
    a word that is named twice.
    """
    if program in {"chgrp", "chmod", "chown"}:
        pairs = list(zip(argv, (*argv[1:], ""), strict=True))
        models = {word.partition("=")[2] for word in argv if word.startswith("--ref")}
        models.update(
            after for word, after in pairs if word.startswith("--ref") and "=" not in word
        )
        named = [after for word, after in pairs if not word.startswith("--ref")]
        return frozenset(models.difference(named)), None
    pair = _moved_into(program, argv)
    if pair is None:
        return frozenset(), None
    source, folder = pair
    return frozenset({folder}), os.path.join(folder, os.path.basename(source.rstrip("/\\")))


def _moved_into(program: str, argv: tuple[str, ...]) -> tuple[str, str] | None:
    """The source and folder of a move by PowerShell, cmd or ``gio``, in the forms read whole."""
    start = 2 if program == "gio" and argv[1:2] and argv[1].lower() == "move" else 1
    if program not in {"mi", "move", "move-item"} and start == 1:
        return None
    words = [word for word in argv[start:] if word.lower() not in _MOVE_SWITCHES]
    names = [word.lower() for word in words]
    if len(words) == 4 and names[0] in _MOVE_SOURCES and names[2] == "-destination":
        words = [words[1], words[3]]
    elif len(words) == 3 and names[1] == "-destination":
        words = [words[0], words[2]]
    if len(words) != 2 or words[0] == words[1] or any(word.startswith("-") for word in words):
        return None
    return words[0], words[1]


def _above_home(word: str, owned: _Owned, env: Mapping[str, str], cwd: str) -> bool:
    """A removal of the whole account is left to the destructive-command rules."""
    try:
        return _holds_home(word, owned, env, cwd)
    except (_BraceLimit, _Unreadable):
        return False


def _untouched(program: str, argv: tuple[str, ...]) -> frozenset[str]:
    """Words ``argv`` names a path with but does not write through.

    An environment's interpreter is often a link to the system's, and an
    option named for Python (``--python``, ``--python-executable``) runs it,
    and so does a program that starts another when it comes first there. What
    an installer does there is another rule's (see ``environments``).
    ``find`` only reads the folders it starts in when every command it runs
    reads. Such a word is still compared by where it leads.
    """
    if program == "find":
        return _find_reads(argv)
    values = {
        value
        for option, value in zip(argv, argv[1:], strict=False)
        if option.startswith("--python") or (option == "-p" and program in _PYTHON_RUNNERS)
    }
    values.update(word.partition("=")[2] for word in argv if word.startswith("--python"))
    if program in _LAUNCHERS:
        started = (word for word in argv[1:] if not (word.startswith("-") or word.isdigit()))
        first = next(started, "")
        if _program(first) == "python":
            values.add(first)
    return frozenset(values)


def _find_commands(argv: tuple[str, ...]) -> list[tuple[tuple[str, ...], bool]]:
    """Each command a ``find`` starts, after its wrappers, and whether its end was found."""
    commands: list[tuple[tuple[str, ...], bool]] = []
    index = 1
    while index < len(argv):
        index += 1
        if argv[index - 1] not in _FIND_STARTS:
            continue
        start = index
        while index < len(argv) and not (
            argv[index] == ";" or argv[index - 1 : index + 1] == ("{}", "+")
        ):
            index += 1
        commands.append((_strip_wrappers(argv[start:index])[0], index < len(argv)))
    return commands


def _find_reads(argv: tuple[str, ...]) -> frozenset[str]:
    """Every word of a ``find`` that changes nothing it finds, except a file it writes.

    Empty when it deletes, or runs a command that is not a plain reader.
    """
    if "-delete" in argv:
        return frozenset()
    for command, ended in _find_commands(argv):
        if not ended or not command:
            return frozenset()
        started = _program(command[0])
        if started not in _TEXT_ONLY and not _reads(started, command):
            return frozenset()
    written = {after for word, after in pairwise(argv) if word in _FIND_FILES}
    return frozenset(argv) - written


def _find_prints(argv: tuple[str, ...]) -> bool:
    """Whether ``argv`` is a ``find`` that only prints, with every word of it known.

    Each command it starts is one of ``_PRINTERS`` or a ``sed`` that picks
    lines. A word the shell could turn into others says no, and so does any
    option not listed here: the paths are then judged as for any program.
    """
    if argv[0] != "find":
        return False
    index = 1
    while index < len(argv):
        word = argv[index]
        index += 1
        if word in _FIND_STARTS:
            start = index
            while index < len(argv) and argv[index] != ";" and argv[index - 1] != "{}":
                index += 1
            command = argv[start:index]
            if argv[index : index + 1] not in {(";",), ("+",)} or not _prints(command):
                return False
            index += 1
        elif word in _FIND_VALUES:
            value = argv[index] if index < len(argv) else "$"
            index += 1
            if not {"$", "`", "{"}.isdisjoint(value):
                return False
            # Without quotes the shell may put the name of a file here.
            if any(fnmatchcase(option, value) for option in _FIND_WRITES):
                return False
        elif word not in _FIND_PLAIN and (word.startswith("-") or _MORE.search(word)):
            return False
    return True


def _prints(command: tuple[str, ...]) -> bool:
    if not command or any(_MORE.search(word) for word in command if word != "{}"):
        return False
    return command[0] in _PRINTERS or _sed_prints(command)


def _sed_prints(argv: tuple[str, ...]) -> bool:
    """``sed`` with one script that only picks lines to print, by number or plain text."""
    words = list(argv[1:])
    while words and _SED_FLAGS.fullmatch(words[0]):
        words.pop(0)
    picks = len(words) == 2 and _SED_PICKS.fullmatch(words[0]) is not None
    return argv[0] == "sed" and picks and words[1] == "{}"


def _written_as_path(word: str) -> bool:
    return "/" in word or os.sep in word or word.startswith(("~", ".", "$"))


def _powershell_reads(program: str, argv: tuple[str, ...]) -> bool:
    """True when ``powershell`` or ``pwsh`` is only running a read cmdlet."""
    if program not in {"powershell", "pwsh"}:
        return False
    words = [word.casefold() for word in argv[1:]]
    if any(word in _PS_WRITES for word in words):
        return False
    return any(word in _PS_READS for word in words)


def _reads(program: str, argv: tuple[str, ...]) -> bool:
    """True when ``program`` is on the reader list and this invocation only reads."""
    if program not in _READERS:
        return False
    if program in {"jq", "yq"} and _in_place(argv):
        return False
    writing = program == "find" and any(word in _FIND_WRITES for word in argv[1:])
    return not writing


def _in_place(argv: tuple[str, ...]) -> bool:
    for word in argv[1:]:
        if word in _IN_PLACE or word.startswith("--in-place=") or word.startswith("--inplace="):
            return True
        # Short options can be written together (``yq -Pi``).
        if word.startswith("-") and not word.startswith("--") and "i" in word:
            return True
    return False


def _dd_hit(
    argv: tuple[str, ...],
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
) -> GuardrailHit | None:
    """``of=`` writes. ``if=`` only reads."""
    for word in argv[1:]:
        if word.startswith("of="):
            hit = _match_path(word[3:], owned, env, cwd)
            if hit is not None:
                return hit
    return None


def _copy_hit(
    argv: tuple[str, ...],
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    *,
    moves: bool = False,
) -> GuardrailHit | None:
    """A read only when every protected path is a source that stays where it is.

    The destination counts when it is protected, and when a source would land
    on a protected path inside it (``cp /tmp/config.yaml ~/.hermes/``). So
    does a second name for a protected file (``ln``, ``cp -l``): a later write
    to that name changes the file, and nothing shows it. A symbolic link shows
    where it leads, so making one is quiet and what goes through it counts,
    in this call as well (see ``_note_link``).
    """
    destination, sources, removes_source = _copy_ends(argv)
    linking = _linking(argv)
    if linking in {"hard", "symbolic"} and not sources and destination is not None:
        # ``ln file`` puts the link in the working directory.
        sources, destination = [destination], "./"
    # What this takes away from where it stands, or gives a second name.
    doubled: Iterable[str] = sources if moves or removes_source or linking == "hard" else []
    if moves and destination is not None and (not sources or _swaps(argv, destination)):
        doubled = [*sources, destination]
    if _program(argv[0]) == "rsync" and not _dry_run(argv):
        # Files that match one there are linked to it, not copied.
        # A relative folder is read from the destination, which may not be there
        # yet, so the working directory's reading is kept too. An option's value
        # can stand last, so each word that may be the destination is tried.
        pairs = zip(argv, (*argv[1:], ""), strict=True)
        models = [after for word, after in pairs if word == "--link-dest"]
        models += [word.partition("=")[2] for word in argv if word.startswith("--link-dest=")]
        models, places = list(dict.fromkeys(models)), dict.fromkeys((*sources, destination or ""))
        beneath = (os.path.join(place, model) for model in models for place in places)
        doubled = chain(doubled, models, beneath)
    # A plain ``mv`` renames a link and leaves what it leads to.
    renames = moves and owned.straight and _copies_plainly(argv) and "{" not in argv[-1]
    for source in doubled:
        unlinks = renames and _plain_name(source)
        hit = _match_path(source, owned, env, cwd, above=True, tree=True, unlinks=unlinks)
        if hit is not None:
            return hit
    if destination is None:
        return None
    # A line can be read more than once. The link a command made the first
    # time is not something it then writes through.
    number = owned.number(argv)
    made = number not in owned.makers
    replaces = _replaces_link(argv)
    links: _Links = "replaced" if replaces else "entered"
    hit = _match_path(
        destination, owned, env, cwd, links=links, wild=True, made=made, reader=number
    )
    if hit is not None:
        return hit
    # ``rsync --delete`` removes what the source does not have.
    mirrors = (
        _program(argv[0]) == "rsync"
        and any(word.startswith("--del") for word in argv)
        and not _dry_run(argv)
    )
    keeps_name = any(not os.path.basename(source) for source in sources) and _keeps_name(
        argv, destination, owned, env, cwd
    )
    for source in sources:
        name = os.path.basename(source)
        if not name and keeps_name and _plain_name(_unslashed(source)):
            name = os.path.basename(_unslashed(source))
        landed = os.path.join(destination, name)
        hit = _match_path(
            landed,
            owned,
            env,
            cwd,
            above=True,
            hedge=False,
            made=made,
            tree=mirrors,
            reader=number,
        )
        if hit is not None:
            return hit
    if moves or linking in {"symbolic", "kept"}:
        return _note_links(argv, destination, sources, linking, owned, env, cwd)
    return None


def _keeps_name(
    argv: tuple[str, ...], destination: str, owned: _Owned, env: Mapping[str, str], cwd: str
) -> bool:
    """Whether a folder written with a slash at its end lands under its own name.

    ``cp -r notes/ x`` makes ``x/notes`` when ``x`` is a folder. The ``cp`` of
    BSD and macOS copies what ``notes`` holds instead, as ``-T`` and ``rsync``
    do. Anything but the plain form of ``cp`` or ``mv`` says no, and so does
    a protected root itself, where the contents would land on the settings.
    """
    return (
        owned.straight
        and sys.platform in _GNU
        and _copies_plainly(argv)
        and not _MORE.search(destination)
        and _surely_folder(owned, destination, env, cwd)
        and not _is_root(owned, destination, env, cwd)
    )


def _copies_plainly(argv: tuple[str, ...]) -> bool:
    """``cp`` or ``mv`` with only the common short options."""
    flags = [word for word in argv[1:] if word.startswith("-")]
    return argv[0] in {"cp", "mv"} and all(_PLAIN_COPY.fullmatch(flag) for flag in flags)


def _unslashed(source: str) -> str:
    return source.rstrip("/\\" if sys.platform == "win32" else "/")


def _swaps(argv: tuple[str, ...], destination: str) -> bool:
    """Whether ``mv`` also moves its last word: ``--exchange``, or braces (``a{,.off}``)."""
    return "{" in destination or any(word.startswith("--e") for word in argv)


def _note_links(
    argv: tuple[str, ...],
    destination: str,
    sources: list[str],
    linking: str | None,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
) -> GuardrailHit | None:
    """Keep the links to protected paths that this copy, move or ``ln`` leaves behind."""
    try:
        # A folder the call itself makes does not settle it: a loop may run the
        # ``mkdir`` later.
        there = _is_folder(owned, destination, env, cwd)
        there = there and _surely_folder(owned, destination, env, cwd)
        enters = destination.endswith("/") or there
        # Read once: a command can name thousands of files.
        number, replaces = owned.number(argv), _replaces_link(argv)
        takes = _takes_links(argv, linking)
        for source in sources:
            # Text alone does not say whether a missing destination is a folder.
            spots = [] if enters and not replaces else [destination]
            if not replaces:
                spots.append(os.path.join(destination, os.path.basename(source.rstrip("/"))))
            carried = [(source, "")]
            if linking != "symbolic":
                carried = _links_carried(source, owned, env, cwd, itself=linking == "kept")
            for target, beneath in carried:
                for spot in spots:
                    if not _note_link(owned, spot + beneath, target, env, cwd, maker=number):
                        return GuardrailHit("settings", _UNREADABLE)
            places = [source] if takes else []
            if linking == "symbolic" and (_GLOB.search(source) or _GLOB.search(destination)):
                # A link that a wildcard names is looked up as a copy is. Its
                # text is read from the folder it stands in.
                places = [source, os.path.join(destination, source)]
            for place in places:
                within, itself = _lands(
                    _program(argv[0]),
                    destination,
                    source,
                    owned,
                    env,
                    cwd,
                    replaces=replaces,
                    many=len(sources) > 1,
                )
                _note_carried(
                    owned,
                    destination,
                    place,
                    env,
                    cwd,
                    within=within,
                    itself=itself,
                    maker=number,
                )
        if linking is None:
            for source in sources:
                _note_gone(owned, source, env, cwd)
    except _Unreadable:
        return GuardrailHit("settings", _UNREADABLE)
    return None


def _takes_links(argv: tuple[str, ...], linking: str | None) -> bool:
    """Whether a copy or move takes the links inside a folder along as links.

    The last option decides: ``cp -aL`` writes what they lead to, ``cp -La``
    keeps them. A dry run of ``rsync`` takes nothing.
    """
    program = _program(argv[0])
    if program == "rsync":
        copies = "L" in _short_letters(argv) or "--copy-links" in argv
        return linking == "kept" and not copies and not _dry_run(argv)
    if program != "cp" or linking != "kept":
        return linking != "symbolic"
    kept = True
    for word in argv[1:]:
        if word == "--":
            break
        if word.startswith("--"):
            if word.startswith("--deref"):
                kept = False
            elif word.startswith(("--a", "--no-d")):
                kept = True
        elif word.startswith("-"):
            for letter in word[1:]:
                if letter in "St":
                    break
                kept = letter != "L" if letter in "LPad" else kept
    return kept


def _lands(
    program: str,
    destination: str,
    source: str,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    *,
    replaces: bool,
    many: bool,
) -> tuple[bool, bool]:
    """Whether ``source`` lands in ``destination`` under its name, and whether as it.

    Both when neither the text nor the disk settles it.
    """
    slash = source.endswith(("/", "\\"))
    contents = os.path.basename(source.rstrip("/\\")) in {"", ".", ".."}
    if program == "rsync":
        return not (slash or contents), slash or contents
    if contents or replaces:
        return False, True
    if many or _surely_folder(owned, destination, env, cwd):
        # The ``cp`` of BSD and macOS copies what a source with a slash holds.
        return True, slash and program == "cp" and sys.platform not in _GNU
    return True, True


def _linking(argv: tuple[str, ...]) -> str | None:
    """Whether a copy makes ``hard`` or ``symbolic`` links, or takes links along (``kept``)."""
    program = _program(argv[0])
    letters, names = _short_letters(argv), [word for word in argv if word.startswith("--")]

    def given(short: str, *prefixes: str) -> bool:
        return not letters.isdisjoint(short) or any(name.startswith(prefixes) for name in names)

    if program == "ln":
        return "symbolic" if given("s", "--sy") else "hard"
    if program == "cp":
        if given("s", "--sy"):
            return "symbolic"
        if given("l", "--l"):
            return "hard"
        return "kept" if given("adPRr", "--a", "--no-d", "--rec", "--p") else None
    if program == "rsync":
        return "kept" if given("al", "--archive", "--links") else None
    return None


def _short_letters(argv: tuple[str, ...]) -> frozenset[str]:
    """The short options in ``argv``, without the values joined to them."""
    valued = _COPY_SHORT_VALUES.get(_program(argv[0]), "")
    letters: set[str] = set()
    for word in argv[1:]:
        if word == "--":
            break
        if word.startswith("-") and not word.startswith("--"):
            for letter in word[1:]:
                letters.add(letter)
                if letter in valued:
                    break
    return frozenset(letters)


def _dry_run(argv: tuple[str, ...]) -> bool:
    """Whether ``rsync`` is only asked what it would do (``-n``, ``--dry-run``)."""
    asked = "n" in _short_letters(argv) or "--dry-run" in argv
    return asked and not any(word.startswith("--no-") for word in argv)


def _replaces_link(argv: tuple[str, ...]) -> bool:
    """Whether a copy replaces a destination that is a link to a folder.

    Without ``-T``, or ``-n`` for ``ln``, it puts the source inside that folder.
    """
    program = _program(argv[0])
    letters, names = {"T"}, ["--no-t"]
    if program == "ln":
        # BSD spells ``-n`` as ``-h`` too, and its ``-F`` removes a folder first.
        letters |= {"n", "h", "F"}
        names.append("--no-d")
    return not letters.isdisjoint(_short_letters(argv)) or any(
        word.startswith(tuple(names)) for word in argv[1:]
    )


def _copy_ends(argv: tuple[str, ...]) -> tuple[str | None, list[str], bool]:
    """Destination, sources, and whether the source is deleted afterwards."""
    program = _program(argv[0])
    target_options = program in _COPY_TARGETS
    positionals: list[str] = []
    destination: str | None = None
    removes_source = False
    index = 1
    while index < len(argv):
        word = argv[index]
        if word == "--":
            positionals.extend(argv[index + 1 :])
            break
        if word == "--remove-source-files":
            removes_source = True
            index += 1
            continue
        if word.startswith("--") and "=" in word:
            flag, value = word.split("=", 1)
            if target_options and flag == "--target-directory":
                destination = value
            index += 1
            continue
        if target_options and word == "--target-directory" and index + 1 < len(argv):
            destination = argv[index + 1]
            index += 2
            continue
        if word.startswith("-"):
            if not word.startswith("--"):
                for at, letter in enumerate(word[1:], start=1):
                    if letter not in _COPY_SHORT_VALUES.get(program, ""):
                        continue
                    value = word[at + 1 :]
                    if not value and index + 1 < len(argv):
                        index += 1
                        value = argv[index]
                    if letter == "t":
                        destination = value
                    break
            index += 1
            continue
        positionals.append(word)
        index += 1
    if destination is None and positionals:
        destination = positionals[-1]
        positionals = positionals[:-1]
    return destination, positionals, removes_source


def _operands(argv: tuple[str, ...]) -> list[str]:
    """Words the program receives, skipping flags. ``--`` ends the flags."""
    words: list[str] = []
    index = 1
    while index < len(argv):
        word = argv[index]
        if word == "--":
            words.extend(argv[index + 1 :])
            break
        if word.startswith("-"):
            bound = _bound_path(word)
            if bound:
                words.append(bound)
            index += 1
            continue
        words.append(word)
        index += 1
    return words


def _bound_path(word: str) -> str | None:
    """The path glued to an option (``--output=path``, ``-o/path``), if any."""
    if word.startswith("--") and "=" in word:
        return word.split("=", 1)[1]
    if word.startswith("-") and not word.startswith("--") and len(word) > 2:
        rest = word[2:]
        return rest[1:] if rest.startswith("=") else rest
    return None


_TEXT_ONLY = frozenset(
    {
        ":",
        "basename",
        "dirname",
        "echo",
        "expr",
        "false",
        "printf",
        "pwd",
        "seq",
        "sleep",
        "true",
        "uname",
        "uptime",
        "whoami",
        "yes",
    }
)
