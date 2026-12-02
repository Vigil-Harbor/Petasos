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
