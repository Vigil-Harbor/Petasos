"""No test may see the Hermes installation of the account that runs it."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from tests.conftest import drop_inherited_hermes_variables

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_inherited_hermes_variables_are_dropped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "a-real-looking-home"))
    monkeypatch.setenv("HERMES_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(tmp_path / "models"))

    drop_inherited_hermes_variables(monkeypatch)

    assert "HERMES_HOME" not in os.environ
    assert "HERMES_RUNTIME_DIR" not in os.environ
    assert os.environ["PETASOS_MODEL_DIR"] == str(tmp_path / "models")


def test_a_test_starts_without_a_hermes_home() -> None:
    assert [name for name in os.environ if name.upper().startswith("HERMES_")] == []
