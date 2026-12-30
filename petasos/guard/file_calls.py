"""Read the file calls of a Python program as the shell commands they stand for.

The program is parsed, never run. ``os.rename(a, b)`` becomes ``mv a b``, in
the order the calls are written, so the rules for commands judge what a call
moves, removes or links, and what a later call then does through a link.

One rule holds for a call that changes files and whose path cannot be read (a
function's argument, a name set twice, an entry of a list, a value that is not
known). It may be given any path the program builds, so it is judged against
all of them. When none of them is protected or stands above a protected path,
the call is quiet, as ``rm -rf "$1"`` is: what comes from outside the program
is not known here. A program that is too long or nested too deep to read asks.
"""

from __future__ import annotations

import ast
import bisect
import math
import re
import shlex
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeGuard, TypeVar

from petasos.guard.mutations import _COPIES, _WHOLE
from petasos.guard.process_calls import (
    _call_names,
    _CommandLiterals,
    _import_names,
    _ParsedProgram,
    _process_commands,
    _ProgramLimit,
    _single_values,
)
from petasos.limits import MAX_PARAM_TEXT_LEN

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from petasos.guard.bounds import _Work

_T = TypeVar("_T")

# Each call as a command, and how many of its leading arguments are paths.
# ``rimraf`` stands for a removal of everything beneath a folder: ``rm -r`` of
# the whole account is left to Hermes's rules for commands, which do not read
# Python.
_CALLS: Mapping[str, tuple[tuple[str, ...], int]] = {
    "open": (("tee",), 1),
    "os.chdir": (("cd",), 1),
    "os.chmod": (("chmod", "0"), 1),
    "os.chown": (("chown", "0"), 1),
    "os.link": (("ln",), 2),
    "os.remove": (("rm",), 1),
    "os.removedirs": (("rmdir",), 1),
    "os.rename": (("mv", "-T"), 2),
    "os.renames": (("mv", "-T"), 2),
    "os.replace": (("mv", "-T"), 2),
    "os.rmdir": (("rmdir",), 1),
    "os.symlink": (("ln", "-sT"), 2),
    "os.truncate": (("tee",), 1),
    "os.unlink": (("rm",), 1),
    "shutil.chown": (("chown", "0"), 1),
    "shutil.copy": (("cp",), 2),
    "shutil.copy2": (("cp",), 2),
    "shutil.copyfile": (("cp",), 2),
    "shutil.copytree": (("cp", "-rT"), 2),
    "shutil.move": (("mv",), 2),
    "shutil.rmtree": (("rimraf",), 1),
}
# The same for a method of a path. ``None`` puts the path after its argument.
_METHODS: Mapping[str, tuple[tuple[str, ...], int]] = {
    "chmod": (("chmod", "0"), 0),
    "hardlink_to": (("ln",), -1),
    "move": (("mv", "-T"), 1),
    "move_into": (("mv",), 1),
    "open": (("tee",), 0),
    "rename": (("mv", "-T"), 1),
    "replace": (("mv", "-T"), 1),
    "rmdir": (("rmdir",), 0),
    "symlink_to": (("ln", "-sT"), -1),
    "touch": (("tee",), 0),
    "unlink": (("rm",), 0),
    "write_bytes": (("tee",), 0),
    "write_text": (("tee",), 0),
}
# A program without one of these names changes no file that is read here.
_NAMES = {name.rpartition(".")[2] for name in (*_CALLS, *_METHODS)} | {"getattr"}
_FILE_HINT = re.compile(rf"\b(?:{'|'.join(sorted(_NAMES))})\b")
_HINT = re.compile(rf"\b(?:{'|'.join(sorted(_NAMES | {'popen', 'subprocess', 'system'}))})\b")
_WILD = re.compile(r"[*?\[]")
_APART = re.compile(r"[/\\~]")
# One line that holds a separator, starts at a home, or is a single name.
_LIKE_PATH = re.compile(r"[^\n\r\0]*[/\\][^\n\r\0]*|~[^\n\r\0]*|[\w.@-]+")
_KEYWORDS = {"src": 0, "source": 0, "path": 0, "file": 0, "dst": 1, "destination": 1}
_PATHS = frozenset({"Path", "PosixPath", "PurePath", "WindowsPath"})
# These hand back the path they are given, or the one its parts build.
_SAME = frozenset(
    {"os.fspath", "str"}
    | {"os.path." + name for name in ("abspath", "expanduser", "join", "normpath", "realpath")}
)
_SAME_METHODS = frozenset({"absolute", "as_posix", "expanduser", "resolve"})
_SEQUENCES = frozenset({"iter", "list", "reversed", "set", "sorted", "tuple"})
_MAX_NESTING = 64
# Where a piece of the program starts and ends, each a line and a column.
_Span = tuple[int, int, int, int]
_Command = tuple[tuple[str, ...], list["ast.expr | None"]]
# After one of these a path may lead somewhere else. Without one, a plain
# write to a path the text spells out is judged by that (see ``program``).
_LEADS = frozenset({"cd", "cp", "ln", "mv"})
_WRITES = frozenset({"cp", "rm", "tee"})
# Programs that change the files they are given.
_CHANGES = _COPIES | _WHOLE | {"dd", "mv", "rm", "sed", "shred", "tee", "truncate", "unlink"}
# These only read the path they are given, or that they are a method of.
_READS = frozenset(
    {"open", "os.stat", "print"}
    | {"os.path." + name for name in ("exists", "getmtime", "getsize", "isdir", "isfile")}
)
_READ_METHODS = frozenset(
    {"exists", "is_dir", "is_file", "open", "read_bytes", "read_text", "stat"}
)
# These hand out what is beneath the path.
_WALKS = frozenset({"glob.glob", "glob.iglob", "os.listdir", "os.scandir", "os.walk"})
_WALK_METHODS = frozenset({"glob", "iterdir", "rglob", "walk"})
# More than this is a document, not a path.
_MAX_PATH = 4096


@dataclass
class _Loop:
    """What one loop goes through, where it stands, and the loop around it."""

    span: _Span
    items: ast.expr
    outer: int | None = None


class _Paths:
    """Fold path expressions to text. What cannot be read is ``None``."""

    def __init__(
        self,
        literals: _CommandLiterals,
        names: Mapping[str, tuple[str, ...]],
        env: Mapping[str, str],
    ) -> None:
        self.literals = literals
        self.names = names
        self.env = env
        # What each name bound more than once is given, by where that ends. Only
        # the reading for ``_Unread`` takes the last one before a use.
        self.given: dict[str, list[tuple[tuple[int, int], ast.expr]]] = {}
        # A text longer than this is not a path.
        self.longest = math.inf
        # The loops that bind each name, in the order they are written.
        self.loops: dict[str, list[_Loop]] = {}
        self.known: dict[ast.expr, str | None] = {}

    def called(self, node: ast.expr) -> tuple[str, ...]:
        """The dotted names ``node`` may be called by, ``os.path.join`` too."""
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and (node.func.id, len(node.args)) in {("getattr", 2), ("getattr", 3)}
        ):
            named, wanted = _call_names(node.args[0], self.names), self.text(node.args[1])
            return tuple(f"{base}.{wanted}" for base in named) if wanted else ()
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
            return tuple(f"{base}.{node.attr}" for base in _call_names(node.value, self.names))
        return _call_names(node, self.names)

    def text(self, node: ast.expr | None, depth: int = 0) -> str | None:
        """The path ``node`` builds. Each expression is worked out, and paid for, once.

        ``*`` stands for a part that cannot be read after a beginning that can.
        """
        if node is None:
            return None
        if node not in self.known:
            if depth > _MAX_NESTING:
                raise _Unfinished
            if not self.literals.read():
                return None
            # What a name that leads back to itself stands for is not known.
            self.known[node] = None
            found = self._joined(node, depth)
            if found is None:
                found = self._filled(node, depth)
            if found is not None and len(found) <= self.longest:
                self.known[node] = self.literals.keep(found)
        return self.known[node]

    def _filled(self, node: ast.expr, depth: int) -> str | None:
        """A literal, or a template (``%``, ``format``, ``join``) with the values it is given."""
        texts = {part: self.text(part, depth + 1) for part in self.literals.parts(node)}
        found = self.literals.filled(
            node, {part: "*" if text is None else text for part, text in texts.items()}
        )
        # A template whose beginning cannot be read is not read either.
        return None if None in texts.values() and (found or "*").startswith("*") else found

    def pieces(self, node: ast.AST) -> list[ast.AST]:
        """What ``node`` is made of: every operand of a chain of ``+`` or ``/``."""
        if not _is_chain(node):
            return list(ast.iter_child_nodes(node))
        found: list[ast.AST] = []
        while _is_chain(node):
            found.append(node.right)
            node = node.left
        return [*found, node]

    def _chain(self, node: ast.expr, depth: int) -> str | None:
        """``a + b + c`` or ``a / b / c``, from its left end and without going deeper."""
        rest: list[ast.BinOp] = []
        while _is_chain(node) and (not rest or node not in self.known):
            rest.append(node)
            node = node.left
        built = self.text(node, depth + 1)
        while rest and built is not None:
            step = rest.pop()
            part = self.text(step.right, depth + 1)
            if not built:
                built = part
                continue
            # Under a folder that is known, what cannot be read may be anything.
            part = "*" if part is None else part
            if isinstance(step.op, ast.Add):
                built += part
            else:
                self.literals.read(len(built))
                built = _under(built, part)
            if len(built) > self.longest or not self.literals.read(len(part)):
                return None
        return built

    def _joined(self, node: ast.expr, depth: int) -> str | None:
        if isinstance(node, ast.Name):
            if node.id in self.loops:
                return self.listed(self._loop(node), depth + 1)
            value = self.literals.bindings.get(node.id) or self._last_given(node)
            return None if value is None else self.text(value, depth + 1)
        if _is_chain(node):
            return self._chain(node, depth)
        if isinstance(node, ast.JoinedStr):
            pieces = [
                self.text(part.value if isinstance(part, ast.FormattedValue) else part, depth + 1)
                for part in node.values
            ]
            if not pieces or pieces[0] is None:
                return None
            return "".join("*" if piece is None else piece for piece in pieces)
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            whole = self.text(node.value, depth + 1)
            return None if whole is None else _under(whole, "..")
        if isinstance(node, ast.Subscript):
            named = "os.environ" in self.called(node.value)
            return self.env.get(self.text(node.slice, depth + 1) or "") if named else None
        if isinstance(node, ast.Call):
            return self._call(node, depth + 1)
        return None

    def _last_given(self, name: ast.Name) -> ast.expr | None:
        given = self.given.get(name.id, ())
        before = bisect.bisect_right(given, _span(name)[:2], key=lambda item: item[0])
        return given[before - 1][1] if before else None

    def _loop(self, name: ast.Name) -> ast.expr:
        """What the loop around ``name`` that binds it goes through, or else the last before it."""
        loops = self.loops[name.id]
        here = _span(name)
        last = max(bisect.bisect_right(loops, here[:2], key=lambda loop: loop.span[:2]) - 1, 0)
        around: int | None = last
        while around is not None:
            if loops[around].span[2:] >= here[2:]:
                return loops[around].items
            around = loops[around].outer
        return loops[last].items

    def _call(self, node: ast.Call, depth: int) -> str | None:
        names = self.called(node.func)
        own = node.func.value if isinstance(node.func, ast.Attribute) else None
        method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if method == "home" and not node.args:
            return "~"
        if not {"os.getenv", "os.environ.get"}.isdisjoint(names):
            return self.env.get(self.text(node.args[0], depth) or "") if node.args else None
        if any(name in _SAME or name.rpartition(".")[2] in _PATHS for name in names):
            parts = [*node.args]
        elif own is not None and (
            method == "joinpath" or (method in _SAME_METHODS and not node.args)
        ):
            parts = [own, *node.args]
        else:
            return None
        built = "" if parts else "."
        for part in parts:
            text = self.text(part, depth)
            if text is None and not built:
                return None
            built = _under(built, "*" if text is None else text)
        return built

    def listed(self, node: ast.expr, depth: int = 0) -> str | None:
        """The names a loop goes through, as the wildcard that covers them."""
        if depth > _MAX_NESTING:
            raise _Unfinished
        if not isinstance(node, ast.Call):
            return None
        names = self.called(node.func)
        first = node.args[0] if node.args else None
        if first is not None and not _SEQUENCES.isdisjoint(names):
            return self.listed(first, depth + 1)
        if not {"glob.glob", "glob.iglob"}.isdisjoint(names):
            return self.text(first, depth)
        if "os.listdir" in names:
            return "*"
        if "os.scandir" in names:
            return _under(self.text(first, depth) or ".", "*")
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"iterdir", "glob"}:
            folder = self.text(node.func.value, depth)
            wanted = "*" if first is None else self.text(first, depth)
            return None if folder is None or wanted is None else _under(folder, wanted)
        return None


def _is_chain(node: ast.AST) -> TypeGuard[ast.BinOp]:
    return isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div))


def _nest(loops: list[_Loop]) -> None:
    """Put ``loops`` in order and tell each which of them it stands in."""
    loops.sort(key=lambda loop: loop.span[:2])
    open_loops: list[int] = []
    for at, loop in enumerate(loops):
        while open_loops and loops[open_loops[-1]].span[2:] <= loop.span[:2]:
            open_loops.pop()
        loop.outer = open_loops[-1] if open_loops else None
        open_loops.append(at)


def _span(node: ast.expr | ast.stmt) -> _Span:
    return node.lineno, node.col_offset, node.end_lineno or 0, node.end_col_offset or 0


def _under(folder: str, name: str) -> str:
    if not folder or name.startswith(("/", "~")) or name[1:2] == ":":
        return name
    return folder if not name else folder.rstrip("/") + "/" + name


def _written(call: ast.Call, name: str, paths: _Paths) -> bool:
    """Whether an ``open`` may write. A mode that cannot be read may."""
    if name.rpartition(".")[2] != "open":
        return True
    at = 0 if isinstance(call.func, ast.Attribute) else 1
    mode = call.args[at] if len(call.args) > at else None
    mode = next((item.value for item in call.keywords if item.arg == "mode"), mode)
    text = "r" if mode is None else paths.text(mode)
    return text is None or not {"w", "a", "x", "+", "*"}.isdisjoint(text)


def _file_command(call: ast.Call, paths: _Paths) -> _Command | None:
    """The command ``call`` stands for, and the expressions that give its paths."""
    for name in paths.called(call.func):
        if name in _CALLS and _written(call, name, paths):
            command, count = _CALLS[name]
            given: list[ast.expr | None] = [*call.args[:count], *([None] * count)][:count]
            for item in call.keywords:
                at = _KEYWORDS.get(item.arg or "", count)
                if at < count:
                    given[at] = item.value
            return command, given
    if isinstance(call.func, ast.Attribute) and call.func.attr in _METHODS:
        command, count = _METHODS[call.func.attr]
        # ``text.replace(a, b)`` has two arguments, a path's has one.
        if (count and len(call.args) != 1) or not _written(call, call.func.attr, paths):
            return None
        own = call.func.value
        if not count:
            return command, [own]
        return command, [call.args[0], own] if count < 0 else [own, call.args[0]]
    return None


def _starts_unread(call: ast.Call, paths: _Paths) -> bool:
    """Whether ``call`` starts a program that changes files, with a word that cannot be read."""
    names = paths.called(call.func)
    if not call.args or not any(
        name in {"os.popen", "os.system"} or name.startswith("subprocess.") for name in names
    ):
        return False
    literals = paths.literals
    given = literals.resolve(call.args[0])
    parts = given.elts if isinstance(given, (ast.List, ast.Tuple)) else [given]
    if not any("*" in (paths.text(part) or "*") for part in parts):
        return False
    return any(
        word.rpartition("/")[2] in _CHANGES
        for node in ast.walk(given)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for word in node.value.split()
    )


def _named_only(node: ast.expr, paths: _Paths) -> tuple[str, ...] | None:
    """The command of a file call that ``node`` names without calling it."""
    for name in paths.called(node):
        owner, _, method = name.rpartition(".")
        if name in _CALLS and name != "open":
            return _CALLS[name][0]
        if method in _METHODS and owner.rpartition(".")[2] in _PATHS:
            return _METHODS[method][0]
    return None


def _started(call: ast.Call, paths: _Paths) -> tuple[str, ...] | None:
    """The program a ``subprocess`` call starts, when it has a path that is put together."""
    if not call.args or not isinstance(call.args[0], (ast.List, ast.Tuple)):
        return None
    items = call.args[0].elts
    if all(isinstance(item, ast.Constant) for item in items):
        return None  # ``process_calls`` reads these.
    if not any(name.startswith("subprocess.") for name in paths.called(call.func)):
        return None
    words = [paths.text(item) for item in items]
    return None if words[0] is None else tuple("unread" if w is None else w for w in words)


class _Unread:
    """The changing calls whose path cannot be read, and the paths they may be given."""

    def __init__(self) -> None:
        self.removes = False
        self.writes = False
        self.enters = False
        # Expressions that are judged or only read where they stand.
        self.settled: set[ast.expr] = set()
        # Folders whose contents the program goes through, links to or enters.
        self.folders: list[ast.expr] = []
        # Values that stand nowhere in the tree by themselves: ``p /= 'x'`` as ``p / 'x'``.
        self.others: list[ast.expr] = []

    def note(self, program: str, words: list[str | None]) -> None:
        """Remember what a call of ``program`` does to the paths missing from ``words``."""
        if words[0] is None:
            self.writes |= program == "tee"
            self.enters |= program == "cd"
            self.removes |= program not in {"cd", "cp", "tee"}
        if len(words) > 1 and words[1] is None:
            self.writes |= program in {"cp", "mv"}

    def lines(self, tree: ast.AST, paths: _Paths, until: float) -> list[str]:
        """The commands that judge every path of the program as such a call would change it."""
        if not (self.removes or self.writes):
            return []
        folders = [text for item in self.folders if (text := paths.text(item))]
        built = [text for text in self._built(tree, paths, until) if _LIKE_PATH.fullmatch(text)]
        found = [("rimraf", folders)]
        found += [("rimraf", built)] if self.removes else []
        found += [("tee", built)] if self.writes else []
        # ``python3/.`` is a path like any other, where ``python3`` would be read as a program.
        return [
            shlex.join([program, "--", *(i if _WILD.search(i) else i + "/." for i in items)])
            for program, items in found
            if items
        ]

    def _built(self, tree: ast.AST, paths: _Paths, until: float) -> list[str]:
        """Every whole path the program builds and hands on."""
        found: dict[str, None] = {}
        # In the order they are written, so a name built up in many steps is not deep.
        pending: list[ast.AST] = [tree, *reversed(self.others)]
        while pending:
            node = pending.pop()
            if time.monotonic() > until or not paths.literals.read(0):
                raise _Unfinished
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                continue
            text = paths.text(node) if isinstance(node, ast.expr) else None
            if text is None:
                pending.extend(paths.pieces(node))
                continue
            if node not in self.settled and len(text) <= _MAX_PATH and text.strip("/\\*. "):
                found[text] = None
            if "*" in text:
                # A part that cannot be read may hold a path of its own.
                pending.extend(
                    child
                    for child in paths.pieces(node)
                    if isinstance(child, ast.expr) and paths.text(child) is None
                )
        return list(found)


def _words(command: tuple[str, ...], paths: list[str | None]) -> tuple[str, ...] | None:
    """``command`` with its paths, when one of them is known."""
    if not any(path is not None for path in paths):
        return None
    return (*command, "--", *(path if path is not None else "unread" for path in paths))


class _Unfinished(Exception):
    """The program is nested too deep, or the time or the text budget to read it is over."""


class _Program:
    """One parsed program: its calls in order, and what its names stand for."""

    def __init__(
        self, tree: ast.AST, env: Mapping[str, str], until: float, budget: int, work: _Work | None
    ) -> None:
        self.tree = tree
        self.until = until
        self.names = _import_names(tree, work)
        single = _single_values(tree, work)
        self.literals = _CommandLiterals(single, work)
        self.literals.remaining = self.literals.work = budget
        self.paths = _Paths(self.literals, self.names, env)
        self.calls: list[ast.Call] = []
        self.repeats = False
        # The paths a rule for the text itself judges.
        self.spelled: set[str] = set()
        self.given: dict[str, list[tuple[tuple[int, int], ast.expr]]] = {}
        self.unread = _Unread()
        # The value of a name bound once is judged where the name is used.
        used: set[str] = set()
        within: dict[ast.AST, ast.expr] = {}
        for node in self._in_time(ast.walk(tree)):
            if isinstance(node, ast.Constant):
                if isinstance(node.value, str) and not _WILD.search(node.value):
                    self.spelled.add(node.value)
            elif isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    used.add(node.id)
            elif isinstance(node, ast.Call):
                self.calls.append(node)
            elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                within |= dict.fromkeys(node.generators, node)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                self.repeats = True
                around = within.get(node, node)
                if isinstance(node.target, ast.Name) and not isinstance(around, ast.comprehension):
                    loop = _Loop(_span(around), node.iter)
                    self.paths.loops.setdefault(node.target.id, []).append(loop)
            elif isinstance(node, (ast.While, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                self.repeats = True
            else:
                self._note_value(node, single)
        self.unread.settled.update(value for name, value in single.items() if name in used)
        for loops in self.paths.loops.values():
            _nest(loops)
        for values in self.given.values():
            values.sort(key=lambda item: item[0])
        self.calls.sort(key=lambda call: (call.end_lineno or 0, call.end_col_offset or 0))

    def _note_value(self, node: ast.AST, single: Mapping[str, ast.expr]) -> None:
        """Remember what a name that is bound more than once is given here."""
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr, ast.AugAssign)):
            targets, value = [node.target], node.value
        for target in targets:
            if value is None or not isinstance(target, ast.Name) or target.id in single:
                continue
            if isinstance(node, ast.AugAssign):
                before = ast.copy_location(ast.Name(target.id, ast.Load()), target)
                value = ast.copy_location(ast.BinOp(before, node.op, value), node)
            self.given.setdefault(target.id, []).append((_span(value)[2:], value))

    def lines(self) -> tuple[list[str], bool]:
        """The commands, and whether one of them may make a path lead somewhere else."""
        commands = [(call, *self._command(call)) for call in self._in_time(self.calls)]
        programs = {words[0] for _call, words in commands if words is not None}
        for node in self._in_time(self._handed_on()):
            if (command := _named_only(node, self.paths)) is not None:
                programs.add(command[0])
                self.unread.note(command[0], [None, None])
        moved = not _LEADS.isdisjoint(programs) or self.unread.enters
        if self.unread.enters and len(self.calls) > 1 and programs - {"cd"}:
            self.unread.removes = True
        lines: list[str] = []
        plain: dict[str, dict[str, None]] = {}
        for call, words in self._in_time(commands):
            if words is None and _starts_unread(call, self.paths):
                self.unread.removes = self.unread.writes = True
            started = _started(call, self.paths) if words is None else None
            if started is not None:
                lines.append(shlex.join(started))
            elif words is None:
                lines += _process_commands(call, self.literals, self.names) if moved else []
            elif moved or words[0] not in _WRITES or not self.spelled.issuperset(words[2:]):
                lines.append(shlex.join(words))
            elif words[0] != "cp" and words[2]:
                # In one command, for a program with many of them.
                name = words[2]
                plain.setdefault(words[0], {})[name if _APART.search(name) else "./" + name] = None
        lines += [shlex.join([program, "--", *names]) for program, names in plain.items()]
        loose = _Paths(self.literals, self.names, self.paths.env)
        loose.loops, loose.given = self.paths.loops, self.given
        loose.longest = _MAX_PATH
        given = [item for values in self.given.values() for item in values]
        self.unread.others = [value for _end, value in sorted(given, key=lambda item: item[0])]
        return lines + self.unread.lines(self.tree, loose, self.until), moved

    def _in_time(self, items: Iterable[_T]) -> Iterator[_T]:
        for item in items:
            # Once the text budget is gone the answer is known, whatever the rest says.
            if time.monotonic() > self.until or not self.literals.read(0):
                raise _Unfinished
            yield item

    def _handed_on(self) -> list[ast.expr]:
        called = {call.func for call in self.calls}
        return [
            node
            for node in self._in_time(ast.walk(self.tree))
            if isinstance(node, (ast.Attribute, ast.Name)) and node not in called
        ]

    def _command(self, call: ast.Call) -> tuple[tuple[str, ...] | None]:
        """The words of the command ``call`` stands for. What it leaves unread is noted."""
        paths, unread = self.paths, self.unread
        found = _file_command(call, paths)
        method = call.func.attr if isinstance(call.func, ast.Attribute) else ""
        own = [call.func.value] if isinstance(call.func, ast.Attribute) else []
        if found is None:
            names = paths.called(call.func)
            if not _WALKS.isdisjoint(names):
                unread.folders += call.args[:1]
                unread.settled.update(call.args[:1])
            elif method in _WALK_METHODS:
                unread.folders += own
                unread.settled.update(own)
            elif not _READS.isdisjoint(names):
                unread.settled.update(call.args)
            elif method in _READ_METHODS:
                unread.settled.update(own)
            return (None,)
        command, given = found
        words = [paths.text(node) for node in given]
        if None in words:
            unread.note(command[0], words)
        else:
            unread.settled.update(node for node in given if node is not None)
        if command[0] in {"cd", "ln"}:
            unread.folders += [node for node in given[:1] if node is not None]
        return (_words(command, words),)


def _file_script(
    source: str,
    env: Mapping[str, str],
    until: float = math.inf,
    *,
    asks: bool = False,
    work: _Work | None = None,
    parsed: _ParsedProgram | None = None,
) -> str | None:
    """The file calls of ``source`` as one shell script, or ``None`` when it is too long to read.

    ``until`` is when the reading stops, on the monotonic clock.
    A program that ``asks`` as too long already is read only for its own file
    calls, and with a small part of the budget.

    Empty when there is nothing to judge. A command the program runs is among
    them once a link or a change of folder can alter what that command names.
    """
    if (_FILE_HINT if asks else _HINT).search(source) is None:
        return ""
    if time.monotonic() > until or (work is not None and work.late()):
        return None
    if len(source) > MAX_PARAM_TEXT_LEN:
        return None
    try:
        tree = (parsed or _ParsedProgram(source, work)).tree()
        if tree is None:
            return ""
        if time.monotonic() > until:
            return None
        budget = MAX_PARAM_TEXT_LEN // 16 if asks else MAX_PARAM_TEXT_LEN
        program = _Program(tree, env, until, budget, work)
        lines, moved = program.lines()
    except (SyntaxError, ValueError):
        # What Python cannot parse has the readings of its text.
        return ""
    except (RecursionError, MemoryError, _Unfinished, _ProgramLimit):
        return None
    if program.literals.remaining < 0:
        return None
    if moved and program.repeats:
        # A call written before a link may run after it.
        lines *= 2
    return "\n".join(lines)
