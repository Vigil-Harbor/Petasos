"""A profile name selects one directory under profiles/ and nothing else."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.hermes.target import profile_home, resolve_target
from tests.hermes.conftest import link_directory

if TYPE_CHECKING:
    from pathlib import Path


def test_a_plain_name_is_a_directory_under_profiles(tmp_path: Path) -> None:
    assert profile_home(tmp_path, "work") == tmp_path / "profiles" / "work"


def test_default_is_the_home_with_no_profile(tmp_path: Path) -> None:
    assert profile_home(tmp_path, "default") == tmp_path
    assert profile_home(tmp_path / "profiles" / "work", "default") == tmp_path


@pytest.mark.parametrize(
    "name",
    [
        "..",
        "../escape",
        "a/b",
        "a\\b",
        # On Windows a drive letter makes the name relative to that drive,
        # so joining it to profiles/ leaves the Hermes home.
        "D:elsewhere",
        "C:..",
        "C:..:",
        "C:",
    ],
)
def test_a_name_that_could_leave_profiles_is_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="not a single directory name"):
        profile_home(tmp_path, name)


def test_the_profile_flag_refuses_a_drive_letter(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a single directory name"):
        resolve_target(home=str(tmp_path), profile="D:elsewhere")


def test_a_profile_that_is_a_link_out_of_the_named_home_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "own" / "profiles" / "work"
    outside.mkdir(parents=True)
    link_directory(tmp_path / "copy" / "profiles" / "work", outside)
    with pytest.raises(ValueError, match="outside that home") as refused:
        resolve_target(home=str(tmp_path / "copy"), profile="work")
    assert str(outside) in str(refused.value)


def test_a_linked_profile_keeps_the_home_it_was_named_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hermes takes the home above from the path, so the one behind the link is not read."""
    outside = tmp_path / "own" / "profiles" / "work"
    outside.mkdir(parents=True)
    linked = tmp_path / "other" / "profiles" / "work"
    link_directory(linked, outside)
    monkeypatch.setenv("HERMES_HOME", str(linked))
    home, reason = resolve_target(home=None, profile=None)
    assert home == linked
    assert f"a link to {outside}" in reason
