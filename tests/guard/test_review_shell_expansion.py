"""Bounded expansion regressions."""

from pathlib import Path

import pytest

from petasos.guard.bounds import _TOO_LONG
from tests.guard.test_review_shell_words import command_hit


def test_incomplete_brace_expansion_is_not_safe(tmp_path: Path) -> None:
    root = tmp_path / "account/guard-home"
    word = f"{root.as_posix()}/con{{f,1}}{{i,2}}{{g,3}}.{{y,4}}{{a,5}}{{m,6}}{{l,7}}"
    hit = command_hit(tmp_path, f"rm -f {word}")
    assert hit is not None and hit.target == _TOO_LONG
    assert command_hit(tmp_path, f"rm -f {root.as_posix()}/ordinary{{a,b}}{{c,d}}") is None


def test_wide_brace_expansion_is_not_built(tmp_path: Path) -> None:
    word = "prefix" * 1000 + "{" + ",".join("x" for _ in range(4000)) + "}"
    hit = command_hit(tmp_path, f"rm -f {word}")
    assert hit is not None and hit.target == _TOO_LONG


@pytest.mark.parametrize(
    ("shell", "reference"), [("cmd /c", "%LARGE%"), ("pwsh -c", "$env:LARGE")]
)
def test_native_variable_expansion_uses_inspection_budget(
    tmp_path: Path, shell: str, reference: str
) -> None:
    script = "echo " + " ".join([reference] * 600)
    hit = command_hit(tmp_path, f"{shell} '{script}'", extra_env={"LARGE": "x" * 1920})
    assert hit is not None and hit.target == _TOO_LONG
    assert (
        command_hit(tmp_path, f"{shell} 'echo {reference}'", extra_env={"LARGE": "hello"}) is None
    )
