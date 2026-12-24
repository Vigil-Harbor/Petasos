"""Every look at the disk while a call is read goes through ``disk.look``."""

from __future__ import annotations

import ast
from pathlib import Path

import petasos.guard

_ROOT = Path(petasos.guard.__file__).parent
# What the guard may use of ``os`` and ``os.path`` without a look at the disk.
_NO_LOOK = frozenset(
    {
        "DirEntry",
        "abspath",
        "altsep",
        "basename",
        "dirname",
        "environ",
        "fspath",
        "getcwd",
        "isabs",
        "join",
        "name",
        "normcase",
        "normpath",
        "path",
        "sep",
        "split",
    }
)
_PATH_METHODS = frozenset(
    {
        "exists",
        "expanduser",
        "glob",
        "is_dir",
        "is_file",
        "is_junction",
        "is_mount",
        "is_symlink",
        "iterdir",
        "lstat",
        "open",
        "read_bytes",
        "read_text",
        "readlink",
        "resolve",
        "rglob",
        "samefile",
        "stat",
        "walk",
    }
)
_MODULE_LOOKS = frozenset(
    {"glob.glob", "glob.iglob", "Path.home", "Path.cwd", "pathlib.Path.home"}
)
# Names that are not paths, though they have a method called like one of a path.
_NOT_PATHS = {
    ("ast", "walk"): "walks a syntax tree",
    ("self", "resolve"): "process_calls: the value of a name in Python code",
    ("literals", "resolve"): "process_calls: the same",
}
# The guard's own functions that look, and so are only passed to ``disk.look``.
_LOOKERS = frozenset(
    {
        "_is_folder_here",
        "_is_link",
        "_is_link_here",
        "_link_text",
        "_look",
        "_resolved",
        "normalize_path_text",
    }
)
_ALLOWED = {
    ("disk.py", "_elsewhere"): "asks for the account's home, not for a file",
    ("disk.py", "_own_hosts"): "the folders this process works in, which no call names",
    ("disk.py", "_is_folder_here"): "a look, made through disk.look",
    ("disk.py", "_is_link_here"): "a look, made through disk.look",
    ("paths.py", "_resolved"): "a look, made through disk.look",
    ("paths.py", "_look"): "a look, made through disk.look",
    ("paths.py", "_link_text"): "a look, made through disk.look",
    ("paths.py", "_is_link"): "a look, made through disk.look",
    ("paths.py", "normalize_path_text"): "paths the host names, before a call is read",
    ("paths.py", "_owned"): "paths the host names, before a call is read",
    ("selfmod.py", "_owned_paths"): "paths the host names, before a call is read",
    ("surface.py", "package_roots"): "where Petasos is installed",
    ("paths.py", "_expand_account"): "asks for an account's home, not for a file",
    ("paths.py", "_written_paths"): "asks for the account's home, not for a file",
    ("paths.py", "_holds_home"): "asks for the account's home, not for a file",
    ("uploads.py", "__init__"): "asks for the account's home, not for a file",
}


def _direct_looks(source: str) -> list[tuple[str, str, int]]:
    """Each look that is not made through ``disk.look``: the outer function, the name, the line."""
    found: list[tuple[str, str, int]] = []

    def visit(node: ast.AST, inside: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inside = inside or node.name
        name = _look_named(node)
        if name:
            found.append((inside, name, getattr(node, "lineno", 0)))
            return
        through = isinstance(node, ast.Call) and ast.unparse(node.func) == "disk.look"
        for child in ast.iter_child_nodes(node):
            if not (through and isinstance(node, ast.Call) and child is node.args[1]):
                visit(child, inside)

    visit(ast.parse(source), "")
    return found


def _look_named(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id if node.id in _LOOKERS or node.id == "open" else ""
    if not isinstance(node, ast.Attribute):
        return ""
    whole = ast.unparse(node)
    owner = ast.unparse(node.value)
    if owner in {"os", "os.path"}:
        return "" if node.attr in _NO_LOOK else whole
    if owner in {"shutil", "tempfile"} or whole in _MODULE_LOOKS:
        return whole
    if node.attr in _LOOKERS:
        return whole
    return whole if node.attr in _PATH_METHODS and (owner, node.attr) not in _NOT_PATHS else ""


def test_the_guard_looks_at_the_disk_in_one_place() -> None:
    found = {
        (path.name, inside, name, line)
        for path in sorted(_ROOT.glob("*.py"))
        for inside, name, line in _direct_looks(path.read_text(encoding="utf-8"))
    }
    assert sorted(item for item in found if item[:2] not in _ALLOWED) == []
    # An exception that is no longer needed is taken off the list.
    assert {item[:2] for item in found} == set(_ALLOWED)


def test_a_look_made_directly_is_seen() -> None:
    for direct in (
        "os.path.isdir(x)",
        "os.lstat(x)",
        "os.scandir(x)",
        "any(map(os.path.exists, x))",
        "glob.iglob(x)",
        "Path(x).is_dir()",
        "entry.is_dir()",
        "_resolved(x)",
        "open(x)",
        "disk.look(work, ask, os.path.realpath(x), None)",
    ):
        assert _direct_looks(f"def f():\n    {direct}\n"), direct
    for routed in (
        "disk.look(work, os.path.isdir, x, False)",
        "disk.look(work, _look, x, None)",
        "os.path.join(x, 'y')",
    ):
        assert _direct_looks(f"def f():\n    {routed}\n") == [], routed
