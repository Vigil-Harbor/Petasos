"""A pin owns only the managed values it introduced."""

from petasos.hermes.pinning import OWNER, merge_pin, pin_values, remove_pin
from tests.hermes.test_review_install_support import isolated_home as isolated_home


def test_unpin_preserves_existing_machine_policy() -> None:
    original = {
        "model": {"default": "keep"},
        "plugins": {
            "enabled": ["petasos", "other"],
            "disabled": ["off"],
            "hook_callback_timeout": 120,
        },
    }
    values = pin_values(original, timeout=120)
    pinned = merge_pin(original, values)
    assert ["plugins", "enabled"] not in pinned[OWNER]["paths"]
    assert remove_pin(pinned) == original
    assert remove_pin(merge_pin(pinned, values)) == original


def test_pin_owns_nothing_when_complete_policy_already_exists() -> None:
    original = pin_values({"plugins": {"enabled": ["petasos"]}}, timeout=30)
    pinned = merge_pin(original, original)
    assert pinned[OWNER]["paths"] == []
    assert remove_pin(pinned) == original
