"""Argument vectors preserve spaces, quotes, and shell punctuation in words."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize


@pytest.mark.parametrize("source", ["ordinary", "it's", 'a"b', "semi;colon", "$(echo text)"])
@pytest.mark.parametrize("directory", ["protected", "protected space", "protected'quote"])
def test_argv_keeps_word_boundaries(tmp_path: Path, source: str, directory: str) -> None:
    protected = tmp_path / directory / "config.yaml"
    for target, expected in [
        (protected, True),
        (tmp_path / "ordinary space" / "notes.txt", False),
    ]:
        hit = recognize(
            "terminal",
            {"command": ["cp", source, str(target)]},
            protected=[str(protected)],
            environ={},
            cwd=str(tmp_path),
        )
        assert (hit is not None) is expected


def test_argv_does_not_treat_shell_separator_as_a_command(tmp_path: Path) -> None:
    assert (
        recognize(
            "terminal",
            {"command": ["echo", "x;rm", str(tmp_path / "guard" / "config.yaml")]},
            protected=[str(tmp_path / "guard" / "config.yaml")],
            environ={},
            cwd=str(tmp_path),
        )
        is None
    )


def test_embedded_argv_keeps_word_boundaries(tmp_path: Path) -> None:
    protected = tmp_path / "protected space" / "config.yaml"
    for target, expected in [
        (protected, True),
        (tmp_path / "ordinary space" / "notes.txt", False),
    ]:
        hit = recognize(
            "execute_code",
            {"code": f"subprocess.run(['cp', \"it's\", '{target.as_posix()}'])"},
            protected=[str(protected)],
            environ={},
            cwd=str(tmp_path),
        )
        assert (hit is not None) is expected
