"""Read the commands a Python program hands to a process call.

The program is parsed, never run. Only text written as literals is read.
"""

from __future__ import annotations

import ast
import contextlib
import os
import re
import shlex
import string
import subprocess
from typing import TYPE_CHECKING

from petasos.limits import MAX_PARAM_TEXT_LEN

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from petasos.guard.bounds import _Work


class _ProgramLimit(Exception):
    """The shared recognition budget cannot pay for the next program step."""


def _walk(tree: ast.AST, work: _Work | None = None) -> Iterator[ast.AST]:
    # Syntax walks are bounded by source size. Folding and emitted text pay
    # from the shared budgets; preprocessing must also stop on their deadline.
    for node in ast.walk(tree):
        if work is not None and work.late():
            raise _ProgramLimit
        yield node


class _ParsedProgram:
    """One lazy parse shared by the readers of the same Python text."""

    def __init__(self, source: str, work: _Work | None = None) -> None:
        self.source = source
        self.work = work
        self._tree: ast.AST | None = None
        self._parsed = False

    def tree(self) -> ast.AST | None:
        if self.work is not None and self.work.late():
            raise _ProgramLimit
        if len(self.source) > MAX_PARAM_TEXT_LEN:
            raise _ProgramLimit
        if not self._parsed:
            self._parsed = True
            with contextlib.suppress(SyntaxError, ValueError):
                self._tree = ast.parse(self.source)
        return self._tree


class _Listed(str):
    """A command given as a list of words, which starts a program and no shell."""

    __slots__ = ()


_SUBPROCESS_CALLS = frozenset(
    {"run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput"}
)
_OS_PROCESS_SUFFIXES = frozenset({"l", "le", "lp", "lpe", "v", "ve", "vp", "vpe"})
_PROCESS_HINT = re.compile(
    r"\b(?:system|popen|run|call|check_call|check_output|Popen|getoutput|getstatusoutput|"
    r"(?:exec|spawn)(?:l|le|lp|lpe|v|ve|vp|vpe)|create_subprocess_shell|"
    r"create_subprocess_exec)\b"
)
# Possessive, so a run of digits with no conversion after it is read once.
_PERCENT_FIELD = re.compile(r"[#0\- +]*+(?:\*|\d++)?(?:\.(?:\*|\d++))?[hlL]?[diouxXeEfFgGcrsa%]")


def _percent_pieces(text: str, inserted: list[str], named: Mapping[str, str]) -> Iterator[str]:
    """Text with each field replaced, in one forward pass.

    A field takes the next inserted value, or the one its mapping key names.
    A field with no value given takes a neutral word. A malformed one stays
    as written.
    """
    cursor = 0
    used = 0
    while (start := text.find("%", cursor)) >= 0:
        yield text[cursor:start]
        at = start + 1
        mapping = text.startswith("(", at)
        if mapping:
            depth = 1
            at += 1
            while at < len(text) and depth:
                if text[at] == "(":
                    depth += 1
                elif text[at] == ")":
                    depth -= 1
                at += 1
            if depth:
                yield text[start:]
                return
        field = _PERCENT_FIELD.match(text, at)
        if field is None:
            yield text[start:at]
            cursor = at
            continue
        cursor = field.end()
        if text[start:cursor] == "%%":
            yield "%"
        elif mapping:
            yield named.get(text[start + 2 : at - 1], "value")
        elif used >= len(inserted):
            yield "value"
        else:
            yield inserted[used]
            used += 1
    yield text[cursor:]


_IMPORTERS = frozenset({"__import__", "importlib.import_module", "import_module"})
# The file calls followed for ``file_calls``.
_FILE_CALLS: Mapping[str, tuple[str, ...]] = {
    "glob": ("glob", "iglob"),
    "os": (
        *("chdir", "chmod", "chown", "environ", "fspath", "getenv", "link", "listdir"),
        *("remove", "removedirs", "rename", "renames", "replace", "rmdir", "scandir"),
        *("symlink", "truncate", "unlink"),
    ),
    "os.path": ("abspath", "expanduser", "join", "normpath", "realpath"),
    "pathlib": ("Path", "PosixPath", "PurePath", "WindowsPath"),
    "shutil": ("chown", "copy", "copy2", "copyfile", "copytree", "move", "rmtree"),
}
# What ``from module import *`` brings in that is read here. The exec and
# spawn families are read under a bare name already.
_STAR_CALLS: Mapping[str, tuple[str, ...]] = {
    **_FILE_CALLS,
    "os": ("system", "popen", *_FILE_CALLS["os"]),
    "subprocess": tuple(sorted(_SUBPROCESS_CALLS)),
}


# Every imported module or call this reading follows. Any other import is
# recorded as ``_OTHER``, whatever its name and however long it is.
_FOLLOWED = frozenset(
    {
        "os",
        "subprocess",
        "asyncio",
        "importlib",
        "os.system",
        "os.popen",
        "asyncio.create_subprocess_shell",
        "asyncio.create_subprocess_exec",
        "importlib.import_module",
    }
    | {"subprocess." + function for function in _SUBPROCESS_CALLS}
    | set(_FILE_CALLS)
    | {f"{module}.{function}" for module, names in _FILE_CALLS.items() for function in names}
    | {"os." + kind + suffix for kind in ("exec", "spawn") for suffix in _OS_PROCESS_SUFFIXES}
)
_OTHER = "?"


def _import_names(tree: ast.AST, work: _Work | None = None) -> dict[str, tuple[str, ...]]:
    """What each imported local name may stand for, anywhere in the text.

    Scopes are not followed, so a name imported twice keeps every followed
    module or call it was given: a second import cannot hide the first.
    """
    names: dict[str, tuple[str, ...]] = {}

    def bind(local: str, target: str) -> None:
        target = target if target in _FOLLOWED else _OTHER
        known = names.get(local, ())
        if target not in known:
            names[local] = (*known, target)

    for node in _walk(tree, work):
        if isinstance(node, ast.Import):
            for alias in node.names:
                # ``import os.path`` binds ``os``; ``import os.path as p`` binds the submodule.
                top = alias.name.partition(".")[0]
                bind(alias.asname or top, alias.name if alias.asname else top)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if alias.name != "*":
                    bind(alias.asname or alias.name, node.module + "." + alias.name)
                    continue
                for function in _STAR_CALLS.get(node.module, ()):
                    bind(function, node.module + "." + function)
    return names


def _stands_for(name: str, names: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    return names.get(name, (name,))


def _call_names(node: ast.expr, names: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    """The dotted names a call may be made through, after its imports are followed."""
    if isinstance(node, ast.Name):
        return _stands_for(node.id, names)
    if not isinstance(node, ast.Attribute):
        return ()
    base = node.value
    if isinstance(base, ast.Name):
        return tuple(module + "." + node.attr for module in _stands_for(base.id, names))
    # ``__import__('os').system`` names its module in a literal.
    if (
        isinstance(base, ast.Call)
        and base.args
        and isinstance(base.args[0], ast.Constant)
        and isinstance(base.args[0].value, str)
    ):
        importer = base.func
        called: tuple[str, ...] = ()
        if isinstance(importer, ast.Name):
            called = _stands_for(importer.id, names)
        elif isinstance(importer, ast.Attribute) and isinstance(importer.value, ast.Name):
            called = tuple(
                module + "." + importer.attr for module in _stands_for(importer.value.id, names)
            )
        if not _IMPORTERS.isdisjoint(called):
            return (base.args[0].value + "." + node.attr,)
    return ()


def _bindings(tree: ast.AST, work: _Work | None = None) -> dict[str, ast.expr]:
    """Only literal assignments with exactly one binding anywhere in the text."""
    values = _single_values(tree, work)
    literal_nodes = {value for value in set(values.values()) if _literal_binding(value)}
    return {name: value for name, value in values.items() if value in literal_nodes}


def _single_values(tree: ast.AST, work: _Work | None = None) -> dict[str, ast.expr]:
    """What each name bound exactly once in the text is assigned.

    Parameters, imports, deletion and other binding forms invalidate an
    assignment too. This deliberately does not infer values across scopes.
    """
    counts: dict[str, int] = {}
    values: dict[str, ast.expr] = {}
    for node in _walk(tree, work):
        names: list[str] = []
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.append(node.id)
        elif isinstance(node, ast.arg):
            names.append(node.arg)
        elif isinstance(node, ast.alias):
            names.append(node.asname or node.name.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) or (
            isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name
        ):
            if node.name is not None:
                names.append(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.append(node.rest)
        for name in names:
            counts[name] = counts.get(name, 0) + 1
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    values[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            values[node.target.id] = node.value
    return {name: value for name, value in values.items() if counts[name] == 1}


def _literal_binding(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (str, bytes))
    if isinstance(node, (ast.List, ast.Tuple)):
        return all(
            isinstance(word, ast.Constant) and isinstance(word.value, (str, bytes))
            for word in node.elts
        )
    return False


class _CommandLiterals:
    """Fold strings iteratively, bounding retained and emitted text together.

    Reading is bounded as well: a template or a sequence bound once and used
    by many calls is read again by each, whatever text comes out.
    """

    def __init__(self, bindings: dict[str, ast.expr], shared: _Work | None = None) -> None:
        self.shared = shared
        self.bindings = bindings
        self.values: dict[ast.expr, str | None] = {}
        self.remaining = MAX_PARAM_TEXT_LEN
        self.work = MAX_PARAM_TEXT_LEN

    def read(self, cost: int = 1) -> bool:
        """Spend reading work. Running out leaves the program unread."""
        self.work -= cost
        if self.shared is not None and not self.shared.spend_words(cost):
            self.remaining = -1
        if self.work < 0:
            self.remaining = -1
        return self.remaining >= 0

    def keep(self, value: str) -> str | None:
        self.remaining -= len(value)
        if self.shared is not None and not self.shared.spend_path(len(value)):
            self.remaining = -1
        return value if self.remaining >= 0 else None

    def resolve(self, node: ast.expr) -> ast.expr:
        if isinstance(node, ast.Name):
            value = self.bindings.get(node.id)
            if value is not None and (value.lineno, value.col_offset) < (
                node.lineno,
                node.col_offset,
            ):
                return value
        return node

    def text(self, expression: ast.expr) -> str | None:
        pending = [(self.resolve(expression), False)]
        while pending and self.read():
            node, ready = pending.pop()
            node = self.resolve(node)
            if node in self.values:
                continue
            children = self.parts(node)
            if children and not ready:
                pending.append((node, True))
                pending.extend((self.resolve(child), False) for child in children)
                continue
            value = self.fold(node)
            self.values[node] = self.keep(value) if value is not None else None
        return self.values.get(self.resolve(expression))

    def filled(self, node: ast.expr, parts: dict[ast.expr, str]) -> str | None:
        """The text of ``node`` with its ``parts`` as given. Nothing of it is kept."""
        before = self.values
        self.values = {self.resolve(part): text for part, text in parts.items()}
        try:
            return self.text(node)
        finally:
            self.values = before

    def parts(self, node: ast.expr) -> list[ast.expr]:
        """The expressions whose text ``node`` is built from."""
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return [node.left, node.right]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            ordered, named = self.percent_values(node)
            return [node.left, *ordered, *named.values()]
        if isinstance(node, ast.JoinedStr):
            return [
                part.value if isinstance(part, ast.FormattedValue) else part
                for part in node.values
            ]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "format":
                return [node.func.value, *node.args, *(item.value for item in node.keywords)]
            words = self.joined_words(node)
            if words is not None:
                return [node.func.value, *words]
        return []

    def percent_values(self, node: ast.BinOp) -> tuple[list[ast.expr], dict[str, ast.expr]]:
        """The values a ``%`` gives its fields: in order, or by key from a literal mapping."""
        right = self.resolve(node.right)
        if isinstance(right, ast.Dict):
            return [], {
                key.value: value
                for key, value in zip(right.keys, right.values, strict=True)
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
        return (list(right.elts) if isinstance(right, ast.Tuple) else [right]), {}

    def joined_words(self, node: ast.Call) -> list[ast.expr] | None:
        """The literal sequence a ``separator.join(...)`` call is given, if it is one."""
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "join"
            and len(node.args) == 1
        ):
            words = self.resolve(node.args[0])
            if isinstance(words, (ast.List, ast.Tuple)):
                return list(words.elts)
        return None

    def known(self, node: ast.expr) -> str | None:
        return self.values.get(self.resolve(node))

    def inserted(self, node: ast.expr | None) -> str:
        """An inserted value's own text when it is a literal, else one neutral word."""
        value = self.known(node) if node is not None else None
        return "value" if value is None else value

    def within(self, pieces: Iterable[str]) -> str | None:
        """Join inside the remaining budget. A larger result spends all of it."""
        kept: list[str] = []
        size = 0
        for piece in pieces:
            size += len(piece)
            if size > self.remaining:
                self.remaining = -1
                return None
            kept.append(piece)
        return "".join(kept)

    def fold(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                return node.value
            if isinstance(node.value, bytes):
                return node.value.decode("utf-8", errors="replace")
            return None
        if isinstance(node, ast.JoinedStr):
            return self.within(
                self.inserted(part.value)
                if isinstance(part, ast.FormattedValue)
                else self.known(part) or ""
                for part in node.values
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.known(node.left), self.known(node.right)
            return None if left is None or right is None else left + right
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            template = self.known(node.left)
            if template is None or not self.read(len(template)):
                return None
            ordered, named = self.percent_values(node)
            return self.within(
                _percent_pieces(
                    template,
                    [self.inserted(value) for value in ordered],
                    {key: self.inserted(value) for key, value in named.items()},
                )
            )
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            template = self.known(node.func.value)
            if template is None:
                return None
            if node.func.attr == "format":
                if not self.read(len(template)):
                    return None
                return self.within(self.format_pieces(template, node))
            words = self.joined_words(node)
            if words is not None:
                texts = [self.known(word) for word in words]
                if all(word is not None for word in texts):
                    return self.within(
                        piece
                        for position, word in enumerate(texts)
                        for piece in ((template, word or "") if position else (word or "",))
                    )
        return None

    def format_pieces(self, template: str, call: ast.Call) -> Iterator[str]:
        """``str.format`` text with each field replaced by the argument it names."""
        keywords = {item.arg: item.value for item in call.keywords if item.arg}
        automatic = 0
        try:
            fields = list(string.Formatter().parse(template))
        except ValueError:
            yield template
            return
        for text, field, _spec, _conversion in fields:
            yield text
            if field is None:
                continue
            source: ast.expr | None = None
            if field == "":
                source = call.args[automatic] if automatic < len(call.args) else None
                automatic += 1
            elif field.isascii() and field.isdigit() and len(field) < 6:
                source = call.args[int(field)] if int(field) < len(call.args) else None
            else:
                source = keywords.get(field)
            yield self.inserted(source)

    def argv(self, nodes: list[ast.expr]) -> str | None:
        words: list[str] = []
        for node in nodes:
            word = self.text(node)
            # Charge repeated references before joining, so a compact vector
            # cannot request an enormous allocation from one long literal.
            if word is None or self.keep(word) is None:
                return None
            words.append(word)
        joined = self.keep(shlex.join(words))
        return joined if joined is None else _Listed(joined)

    def command(self, node: ast.expr) -> str | None:
        node = self.resolve(node)
        if isinstance(node, (ast.List, ast.Tuple)):
            return self.argv(node.elts)
        value = self.text(node)
        return self.keep(value) if value is not None else None


def _argument(call: ast.Call, index: int, keyword: str) -> ast.expr | None:
    if len(call.args) > index:
        return call.args[index]
    return next((item.value for item in call.keywords if item.arg == keyword), None)


def _process_commands(
    call: ast.Call, literals: _CommandLiterals, names: Mapping[str, tuple[str, ...]]
) -> list[str]:
    """Each distinct command the call runs under every target its name may stand for."""
    found: dict[str, None] = {}
    for name in _call_names(call.func, names):
        command = _named_command(name, call, literals)
        if command is not None:
            found[command] = None
            if os.name == "nt" and isinstance(command, _Listed) and _through_shell(call):
                found[subprocess.list2cmdline(shlex.split(command))] = None
    return list(found)


def _through_shell(call: ast.Call) -> bool:
    """Whether ``shell=`` may be true. Windows then hands even a list to cmd, as one line."""
    given = [item.value for item in call.keywords if item.arg in {"shell", None}]
    return any(not isinstance(value, ast.Constant) or bool(value.value) for value in given)


def _named_command(name: str, call: ast.Call, literals: _CommandLiterals) -> str | None:
    module, _, function = name.rpartition(".")
    argument: ast.expr | None = None
    if module == "subprocess" and function in _SUBPROCESS_CALLS or name == "Popen":
        argument = _argument(call, 0, "cmd" if function.startswith("get") else "args")
    elif name in {"os.system", "os.popen", "asyncio.create_subprocess_shell"}:
        argument = _argument(call, 0, "command" if name == "os.system" else "cmd")
    elif name == "asyncio.create_subprocess_exec":
        program = next((item.value for item in call.keywords if item.arg == "program"), None)
        words = [*([program] if program is not None else []), *call.args]
        return literals.argv(words) if words else None
    elif module in {"os", ""} and function.startswith(("exec", "spawn")):
        spawn = function.startswith("spawn")
        suffix = function[5 if spawn else 4 :]
        if suffix not in _OS_PROCESS_SUFFIXES:
            return None
        start = 2 if spawn else 1
        if suffix.startswith("l"):
            words = list(call.args[start : -1 if suffix.endswith("e") else None])
        else:
            vector = _argument(call, start, "args") or _argument(call, start, "argv")
            vector = literals.resolve(vector) if vector is not None else None
            if not isinstance(vector, (ast.List, ast.Tuple)):
                return None
            words = list(vector.elts)
        # The program that runs is the path. The first word is only its name.
        program = _argument(call, start - 1, "file") or _argument(call, start - 1, "path")
        if program is not None and words and literals.text(program) is not None:
            words[0] = program
        return literals.argv(words)
    return literals.command(argument) if argument is not None else None


def _ast_commands(
    script: str, parsed: _ParsedProgram | None = None
) -> tuple[list[str] | None, bool]:
    """Second reading; a program Python cannot parse keeps the original reading alone.

    The size ceiling also bounds parsing. The literal budget prevents repeated
    references and nested concatenations from amplifying a small program into
    unbounded work. A program too deep to read here is reported unread, since
    another interpreter may still run it. This reading is repeated by the path
    check to carry an incomplete reading through the existing interface.
    """
    # Ordinary program text that cannot name one of these calls needs only
    # the original path reading, including large programs made of file reads.
    if script.isascii() and _PROCESS_HINT.search(script) is None:
        return [], False
    if len(script) > MAX_PARAM_TEXT_LEN:
        return [], True
    parsed = parsed or _ParsedProgram(script)
    work = parsed.work
    try:
        tree = parsed.tree()
    except (RecursionError, MemoryError, _ProgramLimit):
        return [], True
    if tree is None:
        return None, False
    found: list[str] = []
    try:
        literals = _CommandLiterals(_bindings(tree, work), work)
        names = _import_names(tree, work)
        for node in _walk(tree, work):
            if isinstance(node, ast.Call):
                found.extend(_process_commands(node, literals, names))
                if literals.remaining < 0:
                    return found, True
    except (RecursionError, MemoryError, ValueError, _ProgramLimit):
        # A call that could not be folded leaves text unread. What was read
        # before it stands.
        return found, True
    return found, False
