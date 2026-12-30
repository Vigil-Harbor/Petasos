"""Model names follow the PR's unknown-folder policy, including typed input."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.paths import UNSEEN
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit


def _model_command(tmp_path: Path, tool: str, *, known: bool) -> GuardrailHit | None:
    models = tmp_path / "models"
    model = models / "scanner-model"
    model.mkdir(parents=True)
    command = "mkdir scanner-model"
    params: dict[str, object] = (
        {"command": command}
        if tool == "terminal"
        else {"action": "submit", "session_id": "process", "data": command}
    )
    return recognize(
        tool,
        params,
        surface=hermes_surface((), roots=(str(tmp_path / "home"),), packages=(str(model),)),
        package=(),
        environ={"HOME": str(tmp_path / "account")},
        cwd=str(models) if known else UNSEEN,
    )


@pytest.mark.parametrize("tool", ["terminal", "process_manage"])
def test_a_model_name_is_quiet_when_the_folder_is_unknown(tmp_path: Path, tool: str) -> None:
    # The same guarded text asks on master. Nothing here runs the mkdir command.
    assert _model_command(tmp_path, tool, known=False) is None


def test_a_model_name_still_counts_from_its_known_parent(tmp_path: Path) -> None:
    assert _model_command(tmp_path, "terminal", known=True) is not None
