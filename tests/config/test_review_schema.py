"""Schema diagnostics preserve setting paths for malformed input."""

from typing import Any

import pytest

from petasos.config.layers import resolve
from petasos.config.schema import ConfigError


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
