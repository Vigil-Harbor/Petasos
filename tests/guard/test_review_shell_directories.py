"""Directory scope and startup-directory regression coverage."""

from pathlib import Path

import pytest

from tests.guard.test_review_shell_words import command_hit


@pytest.mark.parametrize(
    "middle", ["(cd /tmp)", "cd /tmp | true", "cd /tmp & true", "cd missing-directory"]
)
def test_child_or_failed_cd_keeps_parent_directory(tmp_path: Path, middle: str) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"cd {plugins.as_posix()}; {middle}; rm -rf petasos") is not None
    assert command_hit(tmp_path, f"cd {plugins.as_posix()}; {middle}; rm -rf ordinary") is None


@pytest.mark.parametrize("group", ["(cd {plugins})", "cd {plugins} | true", "cd {plugins} & true"])
def test_child_cd_does_not_move_parent(tmp_path: Path, group: str) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert (
        command_hit(tmp_path, f"{group.format(plugins=plugins.as_posix())}; rm -rf petasos")
        is None
    )


def test_top_level_cd_success_and_failure_candidates(tmp_path: Path) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"cd {plugins.as_posix()} && rm -rf petasos") is not None
    assert command_hit(tmp_path, "cd missing-directory; rm -rf petasos", cwd=plugins) is not None
    assert command_hit(tmp_path, f"cd {plugins.as_posix()} && rm -rf ordinary") is None


@pytest.mark.parametrize(
    "launcher", ["pwsh -WorkingDirectory", "pwsh -wd", "pwsh -wo", "env -C", "git -C"]
)
def test_launch_directory_applies_to_relative_paths(tmp_path: Path, launcher: str) -> None:
    # The selected directory is above HOME and the protected root, so the
    # ordinary relative-path hedges cannot accidentally satisfy this check.
    directory = tmp_path
    verb = (
        '-c "Remove-Item account/guard-home/config.yaml"'
        if launcher.startswith("pwsh")
        else "rm account/guard-home/config.yaml"
    )
    benign = (
        '-c "Remove-Item account/guard-home/ordinary"'
        if launcher.startswith("pwsh")
        else "rm account/guard-home/ordinary"
    )
    assert command_hit(tmp_path, f"{launcher} {directory.as_posix()} {verb}") is not None
    assert command_hit(tmp_path, f"{launcher} {directory.as_posix()} {benign}") is None


def test_powershell_start_directory_expands_home(tmp_path: Path) -> None:
    assert (
        command_hit(tmp_path, 'pwsh -wd ~/.. -c "Remove-Item account/guard-home/config.yaml"')
        is not None
    )
    assert (
        command_hit(tmp_path, 'pwsh -wd ~/.. -c "Remove-Item account/guard-home/ordinary"') is None
    )


@pytest.mark.parametrize("launcher", ["env -C", "git -C"])
def test_repeated_start_directories_are_relative(tmp_path: Path, launcher: str) -> None:
    assert (
        command_hit(
            tmp_path, f"{launcher} {tmp_path.as_posix()} -C account rm guard-home/config.yaml"
        )
        is not None
    )
    assert (
        command_hit(
            tmp_path, f"{launcher} {tmp_path.as_posix()} -C account rm guard-home/ordinary"
        )
        is None
    )


def test_start_directory_does_not_change_outer_shell(tmp_path: Path) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"env -C {plugins.as_posix()} true; rm -rf petasos") is None


def test_pipeline_subshell_tracks_its_own_cd(tmp_path: Path) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"true | (cd {plugins.as_posix()}; rm -rf petasos)") is not None
    assert command_hit(tmp_path, f"true | (cd {plugins.as_posix()}); rm -rf petasos") is None


@pytest.mark.parametrize(("shell", "separator"), [("cmd /c", "&"), ("pwsh -c", ";")])
def test_native_failed_cd_keeps_previous_candidate(
    tmp_path: Path, shell: str, separator: str
) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert (
        command_hit(
            tmp_path, f'{shell} "cd missing-directory {separator} rm -rf petasos"', cwd=plugins
        )
        is not None
    )
    assert (
        command_hit(
            tmp_path, f'{shell} "cd missing-directory {separator} rm -rf ordinary"', cwd=plugins
        )
        is None
    )


@pytest.mark.parametrize("launcher", ["env -C", "git -C", "pwsh -wd"])
def test_missing_start_directory_is_not_safe(tmp_path: Path, launcher: str) -> None:
    assert command_hit(tmp_path, launcher) is not None


def test_background_and_list_keeps_parent_directory(tmp_path: Path) -> None:
    plugins = tmp_path / "account/guard-home/plugins"
    assert command_hit(tmp_path, f"cd {plugins.as_posix()} && true & rm -rf petasos") is None
    assert command_hit(tmp_path, f"cd {plugins.as_posix()} && rm -rf petasos &") is not None
