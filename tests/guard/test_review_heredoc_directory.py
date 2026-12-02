"""A here-document's program is judged in the directory its line runs in."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize


def _recognize(command: str, tmp_path: Path) -> object:
    home = tmp_path / ".hermes"
    work = tmp_path / "project"
    (home / "plugins" / "petasos").mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    return recognize(
        "terminal",
        {"command": command.format(home=home.as_posix())},
        protected=(str(home / "plugins" / "petasos"),),
        environ={"HOME": str(tmp_path), "HERMES_HOME": str(home)},
        cwd=str(work),
    )


@pytest.mark.parametrize("joiner", ["\n", " && ", "; "])
def test_relative_path_in_a_here_document_follows_an_earlier_cd(
    tmp_path: Path, joiner: str
) -> None:
    command = (
        "cd {home}/plugins"
        + joiner
        + "python3 - <<'PY'\nimport shutil\nshutil.rmtree('petasos')\nPY"
    )
    assert _recognize(command, tmp_path) is not None


@pytest.mark.parametrize(
    "command",
    [
        "python3 - <<'PY'\nimport shutil\nshutil.rmtree('petasos')\nPY",
        "cd sub\npython3 - <<'PY'\nimport shutil\nshutil.rmtree('petasos')\nPY",
        "python3 -x script.py",
    ],
)
def test_same_program_elsewhere_is_not_a_change(tmp_path: Path, command: str) -> None:
    assert _recognize(command, tmp_path) is None
