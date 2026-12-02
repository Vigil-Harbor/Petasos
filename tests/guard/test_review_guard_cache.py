"""Validation preserves diagnostics and protected-path discovery state."""

import logging
from collections.abc import Iterable
from pathlib import Path

import pytest

from petasos.config.schema import from_mapping
from petasos.config.sections import PetasosConfig
from petasos.guard.guard import ToolCallGuard
from petasos.guard.paths import normalize_path_text
from petasos.pipeline import Pipeline
from petasos.session.frequency import FrequencyTracker


def test_validation_keeps_last_good_paths(tmp_path: Path) -> None:
    config = PetasosConfig()
    path = str(tmp_path / "owned" / "config.yaml")
    failed = False

    def paths() -> Iterable[str]:
        if failed:
            raise OSError("discovery unavailable")
        return [path]

    pipe = Pipeline(config=config)
    guard = ToolCallGuard(pipe, FrequencyTracker(config), config, protected_paths=paths)
    expected = guard.selfmod_target_paths()
    assert expected
    guard.validate_config(config)
    failed = True
    assert guard.selfmod_target_paths() == expected


def test_validation_does_not_repeat_threshold_warning(caplog: pytest.LogCaptureFixture) -> None:
    config = from_mapping(PetasosConfig, {"escalation": {"tier1": 0.0}})
    pipe = Pipeline(config=config)
    guard = ToolCallGuard(pipe, FrequencyTracker(config), config, protected_paths=lambda: [])
    with caplog.at_level(logging.WARNING, logger="petasos.session.guard"):
        for _ in range(3):
            guard.validate_config(config)
            assert guard.scan_weight_cap == 0
    assert len(caplog.records) == 1


def test_validation_does_not_repeat_empty_path_warning(caplog: pytest.LogCaptureFixture) -> None:
    config = PetasosConfig()
    pipe = Pipeline(config=config)
    guard = ToolCallGuard(pipe, FrequencyTracker(config), config, protected_paths=lambda: [])
    with caplog.at_level(logging.WARNING, logger="petasos.session.guard"):
        for _ in range(3):
            guard.validate_config(config)
            assert not guard.selfmod_target_paths()
    assert len(caplog.records) == 1


def test_changed_supplier_paths_are_used_immediately(tmp_path: Path) -> None:
    config = PetasosConfig()
    entries = [str(tmp_path / "first" / "config.yaml")]
    pipe = Pipeline(config=config)
    guard = ToolCallGuard(pipe, FrequencyTracker(config), config, protected_paths=lambda: entries)
    # The guard compares paths in its own normalised form, which folds case on Windows.
    assert guard.selfmod_target_paths() == frozenset(map(normalize_path_text, entries))
    entries[:] = [str(tmp_path / "second" / "config.yaml")]
    assert guard.selfmod_target_paths() == frozenset(map(normalize_path_text, entries))


def test_changed_symlink_target_is_used_immediately(tmp_path: Path) -> None:
    config = PetasosConfig()
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    link = tmp_path / "current"
    link.symlink_to(first, target_is_directory=True)
    pipe = Pipeline(config=config)
    guard = ToolCallGuard(
        pipe, FrequencyTracker(config), config, protected_paths=lambda: [str(link / "config.yaml")]
    )
    assert guard.selfmod_target_paths() == frozenset(
        {normalize_path_text(str(first / "config.yaml"))}
    )
    link.unlink()
    link.symlink_to(second, target_is_directory=True)
    assert guard.selfmod_target_paths() == frozenset(
        {normalize_path_text(str(second / "config.yaml"))}
    )


async def test_profile_change_protects_new_path_without_flagging_ordinary_path(
    tmp_path: Path,
) -> None:
    config = PetasosConfig()
    entries = [str(tmp_path / "first" / "config.yaml")]
    pipe = Pipeline(config=config)
    guard = ToolCallGuard(pipe, FrequencyTracker(config), config, protected_paths=lambda: entries)
    first = await guard.evaluate("write_file", {"path": entries[0]}, "first")
    assert first.selfmod_target == normalize_path_text(entries[0])
    entries[:] = [str(tmp_path / "second" / "config.yaml")]
    second = await guard.evaluate("write_file", {"path": entries[0]}, "second")
    assert second.selfmod_target == normalize_path_text(entries[0])
    ordinary = await guard.evaluate(
        "write_file", {"path": str(tmp_path / "notes.txt")}, "ordinary"
    )
    assert ordinary.selfmod_target is None
