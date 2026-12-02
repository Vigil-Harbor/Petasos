"""Doctor and the host agree on effective plugin settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.hermes.doctor import examine
from petasos.hermes.settings import HermesSettings
from tests.hermes.conftest import healthy_home, write_config

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("settings", ["", "settings: []", "settings: {role: coding}"])
def test_legacy_pause_matches_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: str
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    write_config(
        home,
        "plugins:\n  enabled: [petasos]\n  entries:\n    petasos:\n"
        f"      {settings}\n      config: {{enabled: false, role: research}}\n",
    )
    report = examine(home, home_reason="test")
    assert report.exit_code == 2
    assert report.detail["petasos_enabled"] is False
    runtime = HermesSettings(
        _Store({"enabled": False, "role": "coding" if settings.endswith("}") else "research"})
    )()
    assert runtime.error is None
    assert runtime.armed is False


class _Store:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = values

    def get_config(self, key: str, default: object = None) -> object:
        return self.values.get(key, default)


@pytest.mark.parametrize(
    ("settings", "legacy", "expected"),
    [
        (
            {"enabled": True},
            {"enabled": False, "role": "research"},
            {"enabled": True, "role": "research"},
        ),
        ({"enabled": None}, {"enabled": False}, {"enabled": None}),
        ([], {"enabled": False}, {"enabled": False}),
        ({"role": "coding"}, [], {"role": "coding"}),
        (None, None, {}),
        ({"unowned": True}, {"unowned": False}, {}),
    ],
)
def test_effective_keys_follow_host_precedence(
    settings: object, legacy: object, expected: dict[str, object]
) -> None:
    from petasos.hermes.settings import effective_plugin_settings

    document = {"plugins": {"entries": {"petasos": {"settings": settings, "config": legacy}}}}
    assert effective_plugin_settings(document) == expected


@pytest.mark.parametrize(
    "document", [None, [], {}, {"plugins": []}, {"plugins": {"entries": {"petasos": []}}}]
)
def test_missing_or_nonmapping_entry_has_no_keys(document: object) -> None:
    from petasos.hermes.settings import effective_plugin_settings

    assert effective_plugin_settings(document) == {}
