"""Read the file calls of a Python program as the shell commands they stand for.

The program is parsed, never run. ``os.rename(a, b)`` becomes ``mv a b``, in
the order the calls are written, so the rules for commands judge what a call
moves, removes or links, and what a later call then does through a link.
"""

from __future__ import annotations

import ast
import bisect
import re
import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING

from petasos.guard.process_calls import (
    _call_names,
    _CommandLiterals,
    _import_names,
    _process_commands,
    _single_values,
)
from petasos.limits import MAX_PARAM_TEXT_LEN

if TYPE_CHECKING:
    from collections.abc import Mapping

# The names below that a rule could not already judge by the path alone. Text
# without one of them is not parsed here.
_HINT = re.compile(
    r"\b(?:chdir|chmod|chown|copytree|glob|hardlink_to|iglob|iterdir|link|listdir|move"
    r"|move_into|removedirs|rename|renames|replace|rmdir|rmtree|scandir|subprocess|symlink"
    r"|symlink_to)\b"
)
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
_WILD = re.compile(r"[*?\[]")
_KEYWORDS = {"src": 0, "source": 0, "path": 0, "file": 0, "dst": 1, "destination": 1}
_PATHS = frozenset({"Path", "PosixPath", "PurePath", "WindowsPath"})
# These hand back the path they are given, or the one its parts build.
_SAME = frozenset(
    {"os.fspath", "str"}
    | {"os.path." + name for name in ("abspath", "expanduser", "join", "normpath", "realpath")}
)
_SAME_METHODS = frozenset({"absolute", "as_posix", "expanduser", "resolve"})
_SEQUENCES = frozenset({"iter", "list", "reversed", "set", "sorted", "tuple"})
_MAX_NESTING = 24
# Where a piece of the program starts and ends, each a line and a column.
_Span = tuple[int, int, int, int]
# After one of these a path may lead somewhere else. Without one, a plain
# write to a path the text spells out is judged by that (see ``program``).
_LEADS = frozenset({"cd", "cp", "ln", "mv"})
_WRITES = frozenset({"cp", "rm", "tee"})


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
        # The loops that bind each name, in the order they are written.
        self.loops: dict[str, list[_Loop]] = {}
        self.known: dict[ast.expr, str | None] = {}

    def called(self, node: ast.expr) -> tuple[str, ...]:
        """The dotted names ``node`` may be called by, ``os.path.join`` too."""
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
            return tuple(f"{base}.{node.attr}" for base in _call_names(node.value, self.names))
        return _call_names(node, self.names)

    def text(self, node: ast.expr | None, depth: int = 0) -> str | None:
        """The path ``node`` builds. Each expression is worked out, and paid for, once."""
        if node is None or depth > _MAX_NESTING:
            return None
        if node not in self.known:
            if not self.literals.read():
                return None
            found = self._joined(node, depth)
            if found is None:
                found = self.literals.text(node)
            self.known[node] = found if found is None else self.literals.keep(found)
        return self.known[node]

    def _joined(self, node: ast.expr, depth: int) -> str | None:
        if isinstance(node, ast.Name):
            if node.id in self.loops:
                return self.listed(self._loop(node), depth + 1)
            value = self.literals.bindings.get(node.id)
            return None if value is None else self.text(value, depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
            left, right = self.text(node.left, depth + 1), self.text(node.right, depth + 1)
            if left is None or right is None:
                return None
            return left + right if isinstance(node.op, ast.Add) else _under(left, right)
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            whole = self.text(node.value, depth + 1)
            return None if whole is None else _under(whole, "..")
        if isinstance(node, ast.Subscript):
            named = "os.environ" in self.called(node.value)
            return self.env.get(self.text(node.slice, depth + 1) or "") if named else None
        if isinstance(node, ast.Call):
            return self._call(node, depth + 1)
        return None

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
            if text is None:
                return None
            built = _under(built, text)
        return built

    def listed(self, node: ast.expr, depth: int = 0) -> str | None:
        """The names a loop goes through, as the wildcard that covers them."""
        if depth > _MAX_NESTING or not isinstance(node, ast.Call):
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
    return text is None or not {"w", "a", "x", "+"}.isdisjoint(text)


def _file_command(call: ast.Call, paths: _Paths) -> tuple[str, ...] | None:
    """The command ``call`` stands for, when its paths can be read."""
    for name in paths.called(call.func):
        if name in _CALLS and _written(call, name, paths):
            command, count = _CALLS[name]
            given: list[ast.expr | None] = [*call.args[:count], *([None] * count)][:count]
            for item in call.keywords:
                at = _KEYWORDS.get(item.arg or "", count)
                if at < count:
                    given[at] = item.value
            words = [paths.text(node) for node in given]
            return _words(command, words)
    if isinstance(call.func, ast.Attribute) and call.func.attr in _METHODS:
        command, count = _METHODS[call.func.attr]
        # ``text.replace(a, b)`` has two arguments, a path's has one.
        if (count and len(call.args) != 1) or not _written(call, call.func.attr, paths):
            return None
        own = paths.text(call.func.value)
        if not count:
            return _words(command, [own])
        other = paths.text(call.args[0])
        return _words(command, [other, own] if count < 0 else [own, other])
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


def _words(command: tuple[str, ...], paths: list[str | None]) -> tuple[str, ...] | None:
    """``command`` with its paths. A move or link to a place that is unread still counts."""
    if not paths or paths[0] is None:
        return None
    return (*command, "--", *(path if path is not None else "unread" for path in paths))


def _file_script(source: str, env: Mapping[str, str]) -> str | None:
    """The file calls of ``source`` as one shell script, or ``None`` when it is too long to read.

    Empty when there is nothing to judge. A command the program runs is among
    them once a link or a change of folder can alter what that command names.
    """
    if _HINT.search(source) is None:
        return ""
    if len(source) > MAX_PARAM_TEXT_LEN:
        return None
    try:
        tree = ast.parse(source)
        names = _import_names(tree)
        literals = _CommandLiterals(_single_values(tree))
        paths = _Paths(literals, names, env)
        calls: list[ast.Call] = []
        repeats = False
        # The paths a rule for the text itself judges, and what each comprehension is part of.
        spelled: set[str] = set()
        within: dict[ast.AST, ast.expr] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant):
                if isinstance(node.value, str) and not _WILD.search(node.value):
                    spelled.add(node.value)
            elif isinstance(node, ast.Call):
                calls.append(node)
            elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                within |= dict.fromkeys(node.generators, node)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                repeats = True
                around = within.get(node, node)
                if isinstance(node.target, ast.Name) and not isinstance(around, ast.comprehension):
                    loop = _Loop(_span(around), node.iter)
                    paths.loops.setdefault(node.target.id, []).append(loop)
            elif isinstance(node, (ast.While, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                repeats = True
        for loops in paths.loops.values():
            _nest(loops)
        calls.sort(key=lambda call: (call.end_lineno or 0, call.end_col_offset or 0))
        commands = [(call, _file_command(call, paths)) for call in calls]
        moved = any(words is not None and words[0] in _LEADS for _call, words in commands)
        lines: list[str] = []
        for call, words in commands:
            started = _started(call, paths) if words is None else None
            if started is not None:
                lines.append(shlex.join(started))
            elif words is None:
                lines += _process_commands(call, literals, names) if moved else []
            elif moved or words[0] not in _WRITES or not spelled.issuperset(words[2:]):
                lines.append(shlex.join(words))
    except (SyntaxError, ValueError):
        # What Python cannot parse has the readings of its text.
        return ""
    except (RecursionError, MemoryError):
        return None
    if literals.remaining < 0:
        return None
    if moved and repeats:
        # A call written before a link may run after it.
        lines *= 2
    return "\n".join(lines)
