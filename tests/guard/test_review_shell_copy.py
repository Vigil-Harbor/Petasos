"""Copy target options and positional-boundary regressions."""

from pathlib import Path

import pytest

from petasos.guard.mutations import _copy_ends
from tests.guard.test_review_shell_words import command_hit


@pytest.mark.parametrize(
    ("program", "flags"),
    [("cp", "-t"), ("cp", "-vt "), ("mv", "-t"), ("install", "-t"), ("ln", "-sft")],
)
def test_attached_and_clustered_target_directory(tmp_path: Path, program: str, flags: str) -> None:
    home = tmp_path / "account/guard-home"
    assert (
        command_hit(tmp_path, f"{program} {flags}{home.as_posix()} /tmp/config.yaml") is not None
    )
    assert command_hit(tmp_path, f"{program} {flags}{home.as_posix()} /tmp/ordinary") is None


def test_rsync_times_option_is_not_a_directory(tmp_path: Path) -> None:
    home = tmp_path / "account/guard-home"
    assert (
        command_hit(tmp_path, f"rsync -t /tmp/config.yaml {home.as_posix()}/config.yaml")
        is not None
    )
    assert command_hit(tmp_path, f"rsync -t /tmp/ordinary {home.as_posix()}/ordinary") is None


def test_double_dash_keeps_target_like_names_as_operands() -> None:
    assert _copy_ends(("cp", "--", "-tordinary", "destination")) == (
        "destination",
        ["-tordinary"],
        False,
    )


def test_target_letter_inside_an_option_value_is_not_an_option() -> None:
    assert _copy_ends(("cp", "-Stext", "source", "destination")) == (
        "destination",
        ["source"],
        False,
    )
