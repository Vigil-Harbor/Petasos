"""Migration reports invalid legacy values without weakening or changing input."""

from copy import deepcopy
from typing import Any

import pytest

from petasos.config.layers import resolve
from petasos.config.migrate import migrate
from petasos.hermes.migrate_cmd import migration_problems


@pytest.mark.parametrize("weights", [{123: 1}, {True: 3, "rule": 9}])
def test_non_text_weight_keys_drop_the_whole_field(weights: dict[Any, int]) -> None:
    result = migrate({"frequency_weights": weights})

    assert "frequency_weights" in result.dropped
    assert migration_problems(result)
    assert "frequency" not in result.settings["overrides"]
    assert resolve(result.settings).config.frequency.weights is None


@pytest.mark.parametrize("entities", [[["PERSON"]], [5]])
def test_invalid_entity_extras_are_reported_without_mutating_input(entities: list[Any]) -> None:
    source = {"profile_name": "admin", "presidio_entities_extra": entities}
    before = deepcopy(source)

    result = migrate(source)

    assert source == before
    assert any(
        "overrides.scanners.presidio.entities_extra[0]" in problem
        for problem in migration_problems(result)
    )


@pytest.mark.parametrize(
    ("old", "value", "path"),
    [
        ("scanner_timeout_seconds", 10**400, "scanners.timeout_seconds"),
        ("tier1_threshold", 10**400, "escalation.tier1"),
        ("frequency_weights", {"rule": 10**400}, "frequency.weights.rule"),
    ],
)
def test_oversized_migration_numbers_are_reported(old: str, value: object, path: str) -> None:
    result = migrate({old: value})

    assert any(f"overrides.{path}" in problem for problem in migration_problems(result))


@pytest.mark.parametrize("weights", [{"rule": 1, " rule ": 2}, {" rule ": 2, "rule": 1}])
def test_trimmed_weight_key_collisions_are_reported(weights: dict[str, int]) -> None:
    result = migrate({"frequency_weights": weights})

    assert result.settings["overrides"]["frequency"]["weights"] == weights
    assert any('the name "rule" is repeated' in problem for problem in migration_problems(result))


def test_unique_padded_weight_keys_still_normalize() -> None:
    result = migrate({"frequency_weights": {" rule ": 2}})

    assert resolve(result.settings).config.frequency.weights == {"rule": 2.0}


@pytest.mark.parametrize(
    ("old", "value", "path"),
    [
        ("anonymize", 0, "anonymization.enabled"),
        ("audit_enabled", 1, "audit.enabled"),
        ("frequency_enabled", 1.0, "frequency.enabled"),
        ("max_sessions", 10000.0, "sessions.max"),
    ],
)
def test_wrong_types_equal_to_the_base_are_reported(old: str, value: object, path: str) -> None:
    result = migrate({old: value})

    assert any(f"overrides.{path}" in problem for problem in migration_problems(result))


def test_invalid_boolean_does_not_select_a_level() -> None:
    result = migrate(
        {
            "fail_mode": "closed",
            "tier1_threshold": 10,
            "tier2_threshold": 22,
            "tier3_threshold": 40,
            "presidio_score_threshold": 0.30,
            "anonymize": 1,
        }
    )

    assert result.settings["level"] == "balanced"
    assert any("anonymization.enabled" in problem for problem in migration_problems(result))


@pytest.mark.parametrize("enabled", ["true", "false", 0, 1, None])
def test_invalid_arm_switch_is_dropped_and_reported(enabled: object) -> None:
    result = migrate({"enabled": enabled})

    assert result.settings["enabled"] is True
    assert "enabled" in result.dropped
    assert migration_problems(result)
