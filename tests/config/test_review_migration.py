"""Migration reports invalid legacy values without weakening or changing input."""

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
