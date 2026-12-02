"""Joined program paths retain their home and every literal component."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize


@pytest.mark.parametrize("tool", ["execute_code", "terminal"])
@pytest.mark.parametrize(
    "expression",
    [
        'os.path.join(os.path.expanduser("~/.hermes"), "plugins", "{name}")',
        'os.path.join(os.path.expanduser("~"), ".hermes", "plugins", "{name}")',
        'Path(os.environ["HERMES_HOME"]) / "plugins" / "{name}"',
        'Path.home() / ".hermes" / "plugins" / "{name}"',
        'Path(os.getenv("HERMES_HOME")) / "plugins" / "{name}"',
        'Path(os.path.expanduser("~/.hermes")) / "plugins" / "{name}"',
        'os.path.join("{home}", "plugins", "{name}")',
        'os.path.join(os.environ["HERMES_HOME"], "plugins", "{name}")',
    ],
)
def test_joined_paths_are_checked(tmp_path: Path, tool: str, expression: str) -> None:
    home = tmp_path / ".hermes"
    for name, expected in [("petasos", True), ("ordinary", False)]:
        code = "shutil.rmtree(" + expression.format(home=home.as_posix(), name=name) + ")"
        params = {"code": code} if tool == "execute_code" else {"command": f"python -c '{code}'"}
        hit = recognize(
            tool,
            params,
            protected=(str(home / "plugins" / "petasos"),),
            environ={"HOME": str(tmp_path), "HERMES_HOME": str(home)},
            cwd=str(tmp_path),
        )
        assert (hit is not None) is expected


@pytest.mark.parametrize(
    "expression",
    [
        'os.path.join(os.path.expanduser("~/.hermes"), unknown, "petasos")',
        'Path(os.environ["HERMES_HOME"]) / unknown / "petasos"',
        'Path.home() / ".hermes" / unknown / "petasos"',
        'Path(unknown) / "plugins" / "petasos"',
    ],
)
def test_unresolved_join_is_not_safe(tmp_path: Path, expression: str) -> None:
    assert (
        recognize(
            "execute_code",
            {"code": f"shutil.rmtree({expression})"},
            protected=(str(tmp_path / ".hermes" / "plugins" / "petasos"),),
            environ={"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / ".hermes")},
            cwd=str(tmp_path),
        )
        is not None
    )


@pytest.mark.parametrize("tool", ["execute_code", "terminal"])
@pytest.mark.parametrize(
    "code",
    [
        "import os\nd = '/tmp/out'\nopen(os.path.join(d, 'a.txt'), 'w').write('x')",
        "from pathlib import Path\nimport sys\n(Path(sys.argv[1]) / 'out.txt').write_text('x')",
        "import os\nroot = os.path.join(os.path.dirname(__file__), 'data')\nos.makedirs(root)",
        "from pathlib import Path\n(Path(__file__).parent / 'build' / 'x.json').write_text('1')",
        "import os\nfor n in os.listdir('.'):\n    os.remove(os.path.join('.', n))",
        "import os\nos.remove(os.path.join(os.path.expanduser('~'), name))",
        "from pathlib import Path\n(Path.home() / name / 'notes.txt').write_text('x')",
        "import os\nos.remove(os.path.join(base, 'plugins'))",
    ],
)
def test_ordinary_paths_built_from_variables_are_not_changes(
    tmp_path: Path, tool: str, code: str
) -> None:
    work = tmp_path / "project"
    work.mkdir()
    params = {"code": code} if tool == "execute_code" else {"command": f'python3 -c "{code}"'}
    assert (
        recognize(
            tool,
            params,
            protected=(str(tmp_path / ".hermes" / "plugins" / "petasos"),),
            environ={"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / ".hermes")},
            cwd=str(work),
        )
        is None
    )


@pytest.mark.parametrize(
    "expression",
    [
        'os.path.join(base, "plugins", "petasos")',
        'os.path.join(base, name, "plugins", "petasos")',
        'Path(base) / ".hermes/plugins" / "petasos"',
        'os.path.join(os.environ["HERMES_HOME"], "plugins", name)',
    ],
)
def test_unread_part_beside_protected_names_is_not_safe(tmp_path: Path, expression: str) -> None:
    assert (
        recognize(
            "execute_code",
            {"code": f"shutil.rmtree({expression})"},
            protected=(str(tmp_path / ".hermes" / "plugins" / "petasos"),),
            environ={"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / ".hermes")},
            cwd=str(tmp_path),
        )
        is not None
    )
