"""Environment admission uses the profile selection after taking its version."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from petasos.hermes.doctor_support import use_home
from petasos.hermes.environment import republish
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.parametrize("concurrent_change", [False, True])
def test_republish_uses_raw_selection_with_prior_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, concurrent_change: bool
) -> None:
    home = tmp_path / "profile"
    home.mkdir()
    path = home / "config.yaml"
    original = {"plugins": {"enabled": ["profile-only"], "disabled": ["petasos"]}}
    path.write_text(json.dumps(original))
    read_before_digest = False

    def version() -> bytes:
        nonlocal read_before_digest
        snapshot = path.read_bytes()
        read_before_digest = True
        return snapshot

    def raw_selection(selected: Path) -> object:
        assert selected == home
        assert read_before_digest
        selection = json.loads(path.read_text())
        change()
        return selection

    def admit(enabled: set[str], disabled: set[str], **kwargs: object) -> None:
        if kwargs["expected_config"] != path.read_bytes():
            raise ValueError("selection changed")
        path.write_text(
            json.dumps({"plugins": {"enabled": sorted(enabled), "disabled": sorted(disabled)}})
        )

    def change() -> set[str]:
        if concurrent_change:
            path.write_text(json.dumps({"plugins": {"enabled": ["new"], "disabled": []}}))
        return {"machine-only", "petasos"}

    modules = {
        "hermes_cli.plugins_cmd": SimpleNamespace(
            _get_enabled_set=change,
            _get_disabled_set=lambda: set(),
            _plugin_selection_version=version,
            _admit_and_save_plugin_sets=admit,
            get_hermes_home=lambda: home,
        ),
        "pm.plugins_state": SimpleNamespace(read_home_selection=raw_selection),
    }
    monkeypatch.setattr("petasos.hermes.host.load_module", modules.get)
    with use_home(home):
        ok, text = republish()
    assert ok is not concurrent_change
    if concurrent_change:
        assert "selection changed" in text
        assert json.loads(path.read_text())["plugins"]["enabled"] == ["new"]
    else:
        assert json.loads(path.read_text()) == original


def test_republish_still_works_without_the_raw_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "profile"
    home.mkdir()
    admitted: list[tuple[set[str], set[str]]] = []

    def admit(enabled: set[str], disabled: set[str], **_kwargs: object) -> None:
        admitted.append((enabled, disabled))

    modules = {
        "hermes_cli.plugins_cmd": SimpleNamespace(
            _get_enabled_set=lambda: {"petasos"},
            _get_disabled_set=lambda: set(),
            _plugin_selection_version=lambda: b"v",
            _admit_and_save_plugin_sets=admit,
        ),
    }
    monkeypatch.setattr("petasos.hermes.host.load_module", modules.get)
    with use_home(home):
        ok, _text = republish()
    assert ok
    assert admitted == [({"petasos"}, set())]


class SelectionRaced(Exception):
    """Hermes's name for a proposal another writer overtook."""


@pytest.mark.parametrize("overtaken", [4, 5])
def test_republish_reads_again_when_hermes_changes_the_config_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overtaken: int
) -> None:
    """Hermes turns on its own plugins while a new home's first command runs."""
    enabled = {"petasos"}
    admitted: list[set[str]] = []

    def admit(proposed: set[str], _disabled: set[str], **_kwargs: object) -> None:
        if len(enabled) <= overtaken:
            enabled.add(f"theirs-{len(enabled)}")
            raise SelectionRaced("Plugin configuration changed; retry.")
        admitted.append(proposed)

    modules = {
        "hermes_cli.plugins_cmd": SimpleNamespace(
            _get_enabled_set=lambda: set(enabled),
            _get_disabled_set=lambda: set(),
            _plugin_selection_version=lambda: b"v",
            _admit_and_save_plugin_sets=admit,
        ),
    }
    waits: list[float] = []
    monkeypatch.setattr("petasos.hermes.environment.time.sleep", waits.append)
    monkeypatch.setattr("petasos.hermes.host.load_module", modules.get)
    with use_home(tmp_path):
        ok, text = republish()
    assert ok is (overtaken == 4)
    assert len(waits) == 4
    if ok:
        # What Hermes turned on in between is kept.
        assert admitted == [enabled]
    else:
        assert not admitted
        assert "refused the rebuild 5 times" in text and "settings" not in text and "again" in text
