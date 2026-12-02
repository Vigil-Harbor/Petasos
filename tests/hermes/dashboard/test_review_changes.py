"""Settings writes preserve unrelated edits and expose interrupted resets."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any

import pytest

from petasos.hermes.dashboard.changes import clear_overrides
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
