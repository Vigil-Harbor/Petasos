"""Disabled capabilities need an enable action in operator recommendations."""

from petasos.config.schema import from_mapping
from petasos.config.sections import PetasosConfig
from petasos.scanners.registry import BuildContext, compose, recommendations


def test_disabled_scanners_recommend_enabling_the_existing_entry() -> None:
    config = from_mapping(
        PetasosConfig,
        {"scanners": {"prompt_guard": {"enabled": "off"}, "presidio": {"enabled": "off"}}},
    )
    advice = recommendations(compose(config, BuildContext()), role="support")
    assert any("scanners.prompt_guard.enabled" in line for line in advice)
    assert any("scanners.presidio.enabled" in line for line in advice)
    assert not any("pip install" in line for line in advice)
