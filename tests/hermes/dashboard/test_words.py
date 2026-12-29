"""Every built-in rule has a sentence a person can read."""

from __future__ import annotations

import pytest

from petasos.hermes.dashboard.words import looks_for
from petasos.scanners.minimal.taxonomy import RULE_TAXONOMY

_UNKNOWN = "the scanner's own message"


@pytest.mark.parametrize("rule_id", sorted(RULE_TAXONOMY))
def test_a_built_in_rule_has_its_own_sentence(rule_id: str) -> None:
    """Without one, Activity and Try it show the scanner's message, such as a pattern name."""
    assert looks_for(rule_id, _UNKNOWN) != _UNKNOWN + "."
