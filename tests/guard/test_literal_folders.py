"""A literal character in a folder never erases its resolved reading."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit


_NAMES = ["cashbox", "cash$box", "cash`box", "cash$(box)", "cash%box%"]
_COMMANDS = [
    'env -C "$HERMES_HOME/plugins/petasos" rm plugin.yaml',
    'env --chdir "$HERMES_HOME/plugins/petasos" rm plugin.yaml',
    'env --chdir="$HERMES_HOME/plugins/petasos" rm plugin.yaml',
    'env -C"$HERMES_HOME/plugins/petasos" rm plugin.yaml',
    'git -C "$HERMES_HOME/plugins/petasos" rm plugin.yaml',
    'cd "$HERMES_HOME/plugins/petasos" && rm plugin.yaml',
    'pushd "$HERMES_HOME/plugins/petasos"; rm plugin.yaml',
    'rm "$HERMES_HOME/plugins/petasos/plugin.yaml"',
    'pwsh -WorkingDirectory "$HERMES_HOME/plugins/petasos" -Command "Remove-Item plugin.yaml"',
    "pwsh -Command 'Set-Location \"$env:HERMES_HOME/plugins/petasos\"; Remove-Item plugin.yaml'",
    "pwsh -Command 'Push-Location \"$env:HERMES_HOME/plugins/petasos\"; Remove-Item plugin.yaml'",
    "cmd /c 'cd /d \"%HERMES_HOME%/plugins/petasos\" && del plugin.yaml'",
    "cmd /c 'chdir \"%HERMES_HOME%/plugins/petasos\" && del plugin.yaml'",
]


def _judge(tmp_path: Path, name: str, tool: str, params: dict[str, object]) -> GuardrailHit | None:
    home = tmp_path / name / ".hermes"
    plugin = home / "plugins" / "petasos"
    plugin.mkdir(parents=True, exist_ok=True)
    (plugin / "plugin.yaml").write_text("name: petasos\n", encoding="utf-8")
    return recognize(
        tool,
        params,
        surface=hermes_surface((str(plugin),), roots=(str(home),)),
        package=(),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path / "account")},
        cwd=str(tmp_path / "work"),
    )


@pytest.mark.parametrize("name", _NAMES)
@pytest.mark.parametrize("command", _COMMANDS)
@pytest.mark.parametrize("tool", ["terminal", "process_manage"])
def test_a_folder_from_an_environment_value_keeps_its_literal_characters(
    tmp_path: Path, name: str, command: str, tool: str
) -> None:
    params: dict[str, object] = (
        {"command": command}
        if tool == "terminal"
        else {"action": "submit", "data": command, "session_id": "process"}
    )
    hit = _judge(tmp_path, name, tool, params)
    assert hit is not None and hit.kind == "plugin"


@pytest.mark.parametrize("name", _NAMES)
@pytest.mark.parametrize("key", ["workdir", "cwd"])
@pytest.mark.parametrize("expanded", [False, True])
def test_a_named_folder_keeps_the_resolved_path_beside_an_unknown_reading(
    tmp_path: Path, name: str, key: str, expanded: bool
) -> None:
    folder = (
        str(tmp_path / name / ".hermes" / "plugins" / "petasos")
        if expanded
        else "$HERMES_HOME/plugins/petasos"
    )
    hit = _judge(tmp_path, name, "terminal", {"command": "rm plugin.yaml", key: folder})
    assert hit is not None and hit.kind == "plugin"


@pytest.mark.parametrize("name", _NAMES)
def test_an_ordinary_folder_with_literal_characters_stays_quiet(tmp_path: Path, name: str) -> None:
    hit = _judge(
        tmp_path, name, "terminal", {"command": 'env -C "$HERMES_HOME/notes" rm notes.txt'}
    )
    assert hit is None
