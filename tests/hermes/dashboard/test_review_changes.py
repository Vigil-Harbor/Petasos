"""Settings writes preserve unrelated edits and expose interrupted resets."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any

import pytest

from petasos.hermes.dashboard.changes import clear_overrides, save_settings
from petasos.hermes.dashboard.errors import ApiError
from petasos.hermes.dashboard.values import hermes_merge

if TYPE_CHECKING:
    from pathlib import Path


class Store:
    def __init__(self, **settings: Any) -> None:
        self.settings = settings

    def write(self, values: Any, _plugin: Path) -> None:
        self.settings = hermes_merge(self.settings, values)


def test_reset_all_repairs_non_mapping_overrides(tmp_path: Path) -> None:
    store = Store(overrides=[])
    result = clear_overrides(
        store.settings, None, plugin_dir=tmp_path, write=store.write, secrets={}
    )
    assert result["cleared"] is True
    assert store.settings["overrides"] == {}
    assert result["settings"]["valid"] is True


@pytest.mark.parametrize("error", [OSError, TypeError])
@pytest.mark.parametrize("restore_fails", [False, True])
def test_reset_restores_after_any_second_write_exception(
    tmp_path: Path, error: type[Exception], restore_fails: bool
) -> None:
    store = Store(overrides={"fail_mode": "open", "rules": {"confidence_floor": 0.8}})
    before = deepcopy(store.settings)
    calls = 0

    def write(values: Any, plugin: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 2 or (calls == 3 and restore_fails):
            raise error("write failure")
        store.write(values, plugin)

    with pytest.raises((ApiError, TypeError)) as caught:
        clear_overrides(before, "fail_mode", plugin_dir=tmp_path, write=write, secrets={})
    if restore_fails:
        assert isinstance(caught.value, ApiError)
        assert caught.value.code == "restore_failed"
        assert "repair" in caught.value.message.lower()
        assert "Not saved" not in caught.value.message
        assert store.settings["overrides"] == []
        clear_overrides(store.settings, None, plugin_dir=tmp_path, write=store.write, secrets={})
        assert store.settings["overrides"] == {}
    else:
        assert store.settings == before


def test_save_writes_only_requested_scalars_and_override_patch(tmp_path: Path) -> None:
    stale = {
        "enabled": True,
        "role": "general",
        "level": "balanced",
        "overrides": {"fail_mode": "open"},
    }
    store = Store(
        enabled=False, role="support", level="balanced", overrides={"fail_mode": "degraded"}
    )
    save_settings(
        stale,
        {"level": "strict", "overrides": {"rules": {"confidence_floor": 0.8}}},
        plugin_dir=tmp_path,
        write=store.write,
        secrets={},
    )
    assert store.settings["enabled"] is False
    assert store.settings["role"] == "support"
    assert store.settings["level"] == "strict"
    assert store.settings["overrides"]["fail_mode"] == "degraded"


@pytest.mark.parametrize(
    "candidate,lock,path",
    [
        ({"level": "strict"}, "level", "level"),
        (
            {"overrides": {"rules": {"confidence_floor": 0.8}}},
            "overrides.rules.confidence_floor",
            "overrides.rules.confidence_floor",
        ),
        (
            {"overrides": {"rules": {"confidence_floor": 0.8}}},
            "overrides.rules",
            "overrides.rules.confidence_floor",
        ),
    ],
)
def test_managed_change_is_refused_before_any_write(
    tmp_path: Path, candidate: dict[str, Any], lock: str, path: str
) -> None:
    store = Store(enabled=True, level="balanced", overrides={})
    before = deepcopy(store.settings)
    with pytest.raises(ApiError) as caught:
        save_settings(
            store.settings,
            candidate,
            plugin_dir=tmp_path,
            write=store.write,
            secrets={},
            managed=frozenset({"plugins.entries.petasos.settings." + lock}),
        )
    assert caught.value.code == "managed"
    assert caught.value.path == path
    assert store.settings == before


def test_managed_value_can_be_left_unchanged_while_saving_an_unlocked_sibling(
    tmp_path: Path,
) -> None:
    store = Store(overrides={"rules": {"confidence_floor": 0.8}})
    result = save_settings(
        store.settings,
        {"enabled": False, "overrides": {"rules": {"confidence_floor": 0.8}}},
        plugin_dir=tmp_path,
        write=store.write,
        secrets={},
        managed=frozenset({"plugins.entries.petasos.settings.overrides.rules.confidence_floor"}),
    )
    assert result["saved"] is True
    assert store.settings["enabled"] is False


def test_origin_only_change_does_not_require_restart(tmp_path: Path) -> None:
    from petasos.hermes.dashboard.changes import preview

    store = Store(overrides={})
    patch = {"overrides": {"scanners": {"prompt_guard": {"enabled": "auto"}}}}
    trial = preview(store.settings, patch)
    assert trial["changes"]
    assert "restart" not in trial["applies"]
    saved = save_settings(
        store.settings, patch, plugin_dir=tmp_path, write=store.write, secrets={}
    )
    assert saved["restart"] == []
    reset = clear_overrides(
        store.settings, None, plugin_dir=tmp_path, write=store.write, secrets={}
    )
    assert reset["restart"] == []


def test_reset_restores_when_the_first_write_changes_disk_then_raises(tmp_path: Path) -> None:
    store = Store(overrides={"fail_mode": "open"})
    before = deepcopy(store.settings)
    failed = False

    def write(values: Any, plugin: Path) -> None:
        nonlocal failed
        store.write(values, plugin)
        if not failed:
            failed = True
            raise TypeError("failed after replacing the overrides")

    with pytest.raises(TypeError):
        clear_overrides(before, None, plugin_dir=tmp_path, write=write, secrets={})
    assert store.settings == before


def test_reset_of_unlocked_leaf_preserves_a_managed_sibling(tmp_path: Path) -> None:
    store = Store(
        level="strict", overrides={"fail_mode": "open", "rules": {"confidence_floor": 0.8}}
    )
    result = clear_overrides(
        store.settings,
        "fail_mode",
        plugin_dir=tmp_path,
        write=store.write,
        secrets={},
        managed=frozenset(
            {
                "plugins.entries.petasos.settings.level",
                "plugins.entries.petasos.settings.overrides.rules.confidence_floor",
            }
        ),
    )
    assert result["cleared"] is True
    assert store.settings["overrides"] == {"rules": {"confidence_floor": 0.8}}


def test_save_passes_only_validated_settings_to_the_writer(tmp_path: Path) -> None:
    store = Store(enabled=True)
    save_settings(
        store.settings,
        {"level": "strict", "unrecognised": "value"},
        plugin_dir=tmp_path,
        write=store.write,
        secrets={},
    )
    assert store.settings == {"enabled": True, "level": "strict"}
