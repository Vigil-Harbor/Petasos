"""Regression for PET-326: no product code reads a .env file or the Hub's saved token.

The audit is mention-based. It flags every string that names a ``.env`` file,
every ``HF_TOKEN_PATH`` mention, and every join of ``_hf_home()`` with
``"token"``. A mention that is not a read is allowed by file and enclosing
function, or by file and module-level assignment.
"""

from __future__ import annotations

import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_WALKED = (_ROOT / "petasos", _ROOT / "hermes-plugin")

# (file, enclosing function or module-level assignment): why it is not a read.
_ALLOWED = {
    # Compared with a file's name. A file it matches is not opened, which
    # tests/guard/test_uploads.py checks.
    ("petasos/guard/credentials.py", "VALUE_NAMES"),
    ("petasos/hermes/plugin.py", "protected_paths"),  # paths the agent must not modify
    ("petasos/guard/paths.py", "folders_near"),  # compares a name, opens nothing
    ("petasos/guard/surface.py", "path_kind"),  # compares the parts of a name, opens nothing
    ("petasos/hermes/home.py", "_PROFILE_MARKERS"),  # profile marker
    ("petasos/hermes/doctor_report.py", "_detail"),  # display path
    ("petasos/hermes/dashboard/status.py", "record_signing"),  # display label
    ("petasos/hermes/migrate_cmd.py", "_render"),  # advice text
}


def _names_env(value: object) -> bool:
    return isinstance(value, str) and (value == ".env" or "/.env" in value)


def _is_hf_home_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
    return name == "_hf_home"


def _is_token(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value == "token"


def _uses_hf_home(node: ast.AST) -> bool:
    """Whether ``_hf_home()`` is called anywhere inside ``node``, wrapped or not."""
    return any(_is_hf_home_call(inner) for inner in ast.walk(node))


def _token_join(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        parts = list(node.args)
        return any(map(_uses_hf_home, parts)) and any(map(_is_token, parts))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _uses_hf_home(node.left) and _is_token(node.right)
    return False


class _Audit(ast.NodeVisitor):
    def __init__(self) -> None:
        self.scope: list[str] = []
        self.hits: list[tuple[str, int]] = []

    def _enter(self, name: str, node: ast.AST) -> None:
        self.scope.append(name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter(node.name, node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter(node.name, node)

    def visit_Assign(self, node: ast.Assign) -> None:
        target = node.targets[0]
        if not self.scope and isinstance(target, ast.Name):
            self._enter(target.id, node)
        else:
            self.generic_visit(node)

    def _hit(self, node: ast.AST) -> None:
        self.hits.append(
            (self.scope[-1] if self.scope else "<module>", getattr(node, "lineno", 0))
        )

    def visit_Constant(self, node: ast.Constant) -> None:
        if _names_env(node.value) or node.value == "HF_TOKEN_PATH":
            self._hit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == "HF_TOKEN_PATH":
            self._hit(node)

    def generic_visit(self, node: ast.AST) -> None:
        if _token_join(node):
            self._hit(node)
        super().generic_visit(node)


def audit(source: str, relative: str) -> list[tuple[str, str, int]]:
    """Mentions in ``source`` that the allow-list does not cover."""
    found = _Audit()
    found.visit(ast.parse(source))
    return [
        (relative, scope, line) for scope, line in found.hits if (relative, scope) not in _ALLOWED
    ]


def test_no_credential_file_is_read() -> None:
    flagged: list[tuple[str, str, int]] = []
    for root in _WALKED:
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            relative = path.relative_to(_ROOT).as_posix()
            flagged.extend(audit(path.read_text(encoding="utf-8"), relative))
    assert flagged == []


def test_planted_env_read_is_flagged() -> None:
    planted = (
        "def read(home, name):\n"
        '    path = home / ".env"\n'
        '    return path.read_text(encoding="utf-8")\n'
    )
    assert audit(planted, "petasos/hermes/settings.py") == [
        ("petasos/hermes/settings.py", "read", 2)
    ]
    assert audit('def f(home):\n    return f"{home}/.env"\n', "petasos/x.py")


def test_planted_saved_token_join_is_flagged() -> None:
    planted = (
        "import os\n"
        "def has_token():\n"
        '    path = os.path.join(_hf_home(), "token")\n'
        "    return open(path).read()\n"
    )
    assert audit(planted, "petasos/scanners/prompt_guard.py") == [
        ("petasos/scanners/prompt_guard.py", "has_token", 3)
    ]
    assert audit('import os\nx = os.environ.get("HF_TOKEN_PATH")\n', "petasos/x.py")
    wrapped = 'def f():\n    return (Path(_hf_home()) / "token").read_text()\n'
    assert audit(wrapped, "petasos/x.py") == [("petasos/x.py", "f", 2)]


def test_allow_listed_mentions_pass() -> None:
    source = 'def protected_paths(home):\n    return [home / ".env"]\n'
    assert audit(source, "petasos/hermes/plugin.py") == []
    assert audit(source, "petasos/hermes/other.py") != []
