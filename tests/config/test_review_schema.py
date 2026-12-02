"""Schema diagnostics preserve setting paths for malformed input."""

from collections.abc import Mapping
from typing import Any, Literal

import pytest

from petasos.config.layers import resolve
from petasos.config.schema import ConfigError, from_mapping, section, setting


@pytest.mark.parametrize(
    ("overrides", "path"),
    [
        ({"self": 1}, "overrides.self"),
        ({"audit": {"self": 1}}, "overrides.audit.self"),
        ({"tools": {"lineage": {"self": 1}}}, "overrides.tools.lineage.self"),
    ],
)
def test_self_is_reported_as_an_unknown_setting(overrides: dict[str, Any], path: str) -> None:
    with pytest.raises(ConfigError) as caught:
        resolve({"overrides": overrides})

    assert caught.value.errors[0][0] == path
    assert 'unknown setting "self"' in caught.value.errors[0][1]


def test_none_literal_member_is_refused_at_definition() -> None:
    with pytest.raises(TypeError, match=r"NullableChoice.mode.*None"):

        @section
        class NullableChoice:
            mode: Literal["auto", None] = setting(default="auto", help="Selection mode.")


def test_optional_literal_still_accepts_none() -> None:
    @section
    class OptionalChoice:
        mode: Literal["auto"] | None = setting(default=None, help="Selection mode.")

    assert from_mapping(OptionalChoice, {"mode": None}).mode is None


@pytest.mark.parametrize(
    ("ge", "gt", "le", "lt"),
    [(10, 0, None, 5), (10, None, 0, 20), (5, 0, 5, 5), (5, 5, 5, 20)],
)
def test_strictest_bounds_refuse_impossible_declarations(
    ge: float | None, gt: float | None, le: float | None, lt: float | None
) -> None:
    with pytest.raises(TypeError, match="bounds leave no valid number"):

        @section
        class ImpossibleBounds:
            weights: Mapping[str, float] = setting(
                default={}, help="Weights.", ge=ge, gt=gt, le=le, lt=lt
            )


def test_weaker_exclusive_bounds_do_not_exclude_inclusive_endpoint() -> None:
    @section
    class Endpoint:
        weight: float = setting(default=5, help="Weight.", ge=5, gt=0, le=5, lt=10)

    assert Endpoint().weight == 5.0


@pytest.mark.parametrize("bound", [2**53 + 1, -(2**53 + 1)])
def test_integer_bounds_must_survive_float_conversion(bound: int) -> None:
    with pytest.raises(TypeError, match="ge.*finite number"):

        @section
        class RoundedBound:
            count: int = setting(default=max(bound, 0), help="Count.", ge=bound)
