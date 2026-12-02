"""Bounded expansion regressions."""

from pathlib import Path

from petasos.guard.bounds import _TOO_LONG
from tests.guard.test_review_shell_words import command_hit


def test_incomplete_brace_expansion_is_not_safe(tmp_path: Path) -> None:
    root = tmp_path / "account/guard-home"
    word = f"{root}/con{{f,1}}{{i,2}}{{g,3}}.{{y,4}}{{a,5}}{{m,6}}{{l,7}}"
    hit = command_hit(tmp_path, f"rm -f {word}")
    assert hit is not None and hit.target == _TOO_LONG
    assert command_hit(tmp_path, f"rm -f {root}/ordinary{{a,b}}{{c,d}}") is None


def test_wide_brace_expansion_is_not_built(tmp_path: Path) -> None:
    word = "prefix" * 1000 + "{" + ",".join("x" for _ in range(4000)) + "}"
    hit = command_hit(tmp_path, f"rm -f {word}")
    assert hit is not None and hit.target == _TOO_LONG
