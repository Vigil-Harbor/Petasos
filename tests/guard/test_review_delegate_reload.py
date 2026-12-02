"""Reload validation uses the candidate's delegate alias rules."""

import pytest

from petasos.config.schema import from_mapping
from petasos.config.sections import PetasosConfig
from petasos.guard.guard import ToolCallGuard
from petasos.pipeline import Pipeline
from petasos.session.frequency import FrequencyTracker


def _guard(config: PetasosConfig) -> ToolCallGuard:
    return ToolCallGuard(
        Pipeline(config=config), FrequencyTracker(config), config, protected_paths=lambda: []
    )


def test_candidate_can_remove_active_alias() -> None:
    active = from_mapping(PetasosConfig, {"tools": {"aliases": {"helper": "worker"}}})
    candidate = from_mapping(
        PetasosConfig, {"tools": {"delegate_names": ["helper"], "exempt": ["worker"]}}
    )
    guard = _guard(active)
    _guard(candidate)
    guard.validate_config(candidate)
    guard.apply_config(candidate)
    assert guard.config == candidate


def test_candidate_cannot_restore_exempt_builtin_delegate() -> None:
    active = from_mapping(PetasosConfig, {"tools": {"aliases": {"bash": "elsewhere"}}})
    candidate = from_mapping(
        PetasosConfig, {"tools": {"delegate_names": ["bash"], "exempt": ["exec"]}}
    )
    guard = _guard(active)
    with pytest.raises(ValueError, match="delegate.*exempt"):
        _guard(candidate)
    with pytest.raises(ValueError, match="delegate.*exempt"):
        guard.apply_config(candidate)
    assert guard.config == active
