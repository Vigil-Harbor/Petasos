"""Directory scope and startup-directory regression coverage."""

from pathlib import Path

import pytest

from tests.guard.test_review_shell_words import command_hit


@pytest.mark.parametrize(
    "middle", ["(cd /tmp)", "cd /tmp | true", "cd /tmp & true", "cd missing-directory"]
)
def test_child_or_failed_cd_keeps_parent_directory(tmp_path: Path, middle: str) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"cd {plugins}; {middle}; rm -rf petasos") is not None
    assert command_hit(tmp_path, f"cd {plugins}; {middle}; rm -rf ordinary") is None


@pytest.mark.parametrize("group", ["(cd {plugins})", "cd {plugins} | true", "cd {plugins} & true"])
def test_child_cd_does_not_move_parent(tmp_path: Path, group: str) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"{group.format(plugins=plugins)}; rm -rf petasos") is None


def test_top_level_cd_success_and_failure_candidates(tmp_path: Path) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"cd {plugins} && rm -rf petasos") is not None
    assert command_hit(tmp_path, "cd missing-directory; rm -rf petasos", cwd=plugins) is not None
    assert command_hit(tmp_path, f"cd {plugins} && rm -rf ordinary") is None
