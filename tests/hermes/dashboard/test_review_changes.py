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


def test_last_weight_removal_restores_inherited_risk_points(tmp_path: Path) -> None:
    from petasos.config.layers import resolve
    from petasos.hermes.dashboard.catalog import preview_settings, read_settings
    from petasos.session.frequency import FrequencyTracker

    rule = "petasos.syntactic.injection.test"
    store = Store(overrides={"frequency": {"weights": {rule: 1.0}, "enabled": True}})
    candidate = {
        "remove": {"frequency.weights": [rule]},
        "overrides": {"frequency": {"weights": {}}},
    }
    previewed = preview_settings(store.settings, candidate)
    saved = save_settings(
        store.settings, candidate, plugin_dir=tmp_path, write=store.write, secrets={}
    )
    assert "weights" not in store.settings["overrides"].get("frequency", {})
    assert store.settings["overrides"]["frequency"]["enabled"] is True
    assert previewed["stored"] == saved["stored"]
    for body in (previewed, saved, read_settings(store.settings, secrets={})):
        row = next(row for row in body["settings"] if row["path"] == "frequency.weights")
        assert row["value"] is None
        assert row["origin"] == "default"
    assert FrequencyTracker(resolve(store.settings).config).weight_of([rule]) == 10.0


def test_intentionally_empty_weights_keep_their_meaning(tmp_path: Path) -> None:
    from petasos.config.layers import resolve
    from petasos.hermes.dashboard.catalog import preview_settings
    from petasos.session.frequency import FrequencyTracker

    store = Store(overrides={"frequency": {"weights": {}}})
    for candidate in ({"level": "strict"}, {"remove": {"frequency.weights": ["not-stored"]}}):
        previewed = preview_settings(store.settings, candidate)
        saved = save_settings(
            store.settings, candidate, plugin_dir=tmp_path, write=store.write, secrets={}
        )
        assert previewed["stored"] == saved["stored"]
        row = next(row for row in saved["settings"] if row["path"] == "frequency.weights")
        assert row["value"] == {}
        assert store.settings["overrides"]["frequency"]["weights"] == {}
        assert (
            FrequencyTracker(resolve(store.settings).config).weight_of(
                ["petasos.syntactic.injection.test"]
            )
            == 0.0
        )


@pytest.mark.parametrize("changed_before_raise", [False, True])
def test_unavailable_removal_writer_preserves_original_refusal_or_restores(
    tmp_path: Path, changed_before_raise: bool
) -> None:
    store = Store(overrides={"tools": {"aliases": {"shell": "terminal"}}})
    before = deepcopy(store.settings)
    failed = False

    def write(values: Any, plugin: Path) -> None:
        nonlocal failed
        if not failed:
            failed = True
            if changed_before_raise:
                store.write(values, plugin)
            raise RuntimeError("writer unavailable")
        if not changed_before_raise:
            raise RuntimeError("writer still unavailable")
        store.write(values, plugin)

    with pytest.raises(ApiError) as caught:
        save_settings(
            before,
            {"remove": {"tools.aliases": ["shell"]}},
            plugin_dir=tmp_path,
            write=write,
            secrets={},
            read=lambda: deepcopy(store.settings),
        )
    assert caught.value.code == "writer_unavailable"
    assert caught.value.status == 503
    assert store.settings == before


@pytest.mark.parametrize("concurrent_edit", [False, True])
def test_removal_rechecks_mapping_before_clearing(tmp_path: Path, concurrent_edit: bool) -> None:
    store = Store(overrides={"tools": {"aliases": {"shell": "terminal"}}})
    before = deepcopy(store.settings)
    first = True

    def read() -> dict[str, Any]:
        nonlocal first
        if not first and concurrent_edit:
            store.settings["overrides"]["tools"]["aliases"]["new"] = "execute_code"
        first = False
        return deepcopy(store.settings)

    def save() -> dict[str, Any]:
        return save_settings(
            before,
            {"remove": {"tools.aliases": ["shell"]}},
            plugin_dir=tmp_path,
            write=store.write,
            secrets={},
            read=read,
        )

    if concurrent_edit:
        with pytest.raises(ApiError) as caught:
            save()
        assert caught.value.code == "settings_conflict"
        assert caught.value.status == 409
        assert store.settings["overrides"]["tools"]["aliases"] == {
            "shell": "terminal",
            "new": "execute_code",
        }
    else:
        assert save()["saved"] is True
        assert store.settings["overrides"]["tools"]["aliases"] == {}


def test_later_mapping_conflict_keeps_earlier_saved_mapping(tmp_path: Path) -> None:
    rule = "petasos.syntactic.command.test"
    store = Store(
        overrides={
            "tools": {"aliases": {"shell": "terminal"}},
            "rules": {"severity_overrides": {rule: "low"}},
        }
    )

    def write(values: Any, plugin: Path) -> None:
        store.write(values, plugin)
        store.settings["overrides"]["rules"]["severity_overrides"]["other"] = "medium"

    with pytest.raises(ApiError) as caught:
        save_settings(
            store.settings,
            {"remove": {"tools.aliases": ["shell"], "rules.severity_overrides": [rule]}},
            plugin_dir=tmp_path,
            write=write,
            secrets={},
            read=lambda: deepcopy(store.settings),
        )
    assert caught.value.code == "settings_conflict"
    assert caught.value.path == "rules.severity_overrides"
    assert "already changed" in caught.value.message
    assert store.settings["overrides"] == {
        "tools": {"aliases": {}},
        "rules": {"severity_overrides": {rule: "low", "other": "medium"}},
    }


def test_unsetting_weights_rechecks_the_section_it_must_replace(tmp_path: Path) -> None:
    store = Store(overrides={"frequency": {"weights": {"rule": 1.0}, "half_life_seconds": 60}})
    first = True

    def read() -> dict[str, Any]:
        nonlocal first
        if not first:
            store.settings["overrides"]["frequency"]["half_life_seconds"] = 120
        first = False
        return deepcopy(store.settings)

    with pytest.raises(ApiError) as caught:
        save_settings(
            store.settings,
            {"remove": {"frequency.weights": ["rule"]}},
            plugin_dir=tmp_path,
            write=store.write,
            secrets={},
            read=read,
        )
    assert caught.value.code == "settings_conflict"
    assert store.settings["overrides"]["frequency"] == {
        "weights": {"rule": 1.0},
        "half_life_seconds": 120,
    }


def test_failed_weight_unset_restores_the_whole_section(tmp_path: Path) -> None:
    store = Store(overrides={"frequency": {"weights": {"rule": 1.0}, "half_life_seconds": 120}})
    before = deepcopy(store.settings)
    failed = False

    def write(values: Any, plugin: Path) -> None:
        nonlocal failed
        store.write(values, plugin)
        if not failed:
            failed = True
            raise OSError("failed after the clear")

    with pytest.raises(ApiError) as caught:
        save_settings(
            before,
            {"remove": {"frequency.weights": ["rule"]}},
            plugin_dir=tmp_path,
            write=write,
            secrets={},
            read=lambda: deepcopy(store.settings),
        )
    assert caught.value.code == "write_failed"
    assert store.settings == before


@pytest.mark.parametrize("names", [["shell2"], ["shell2", "own"]])
def test_interrupted_entry_removal_preserves_every_other_setting(
    tmp_path: Path, names: list[str]
) -> None:
    store = Store(
        overrides={
            "fail_mode": "closed",
            "tools": {"aliases": {"shell2": "terminal", "own": "terminal"}, "enabled": False},
        }
    )

    def interrupted(values: Any, plugin: Path) -> None:
        store.write(values, plugin)
        raise SystemExit("interrupted after a write")

    with pytest.raises(SystemExit):
        save_settings(
            store.settings,
            {"remove": {"tools.aliases": names}},
            plugin_dir=tmp_path,
            write=interrupted,
            secrets={},
        )
    assert store.settings["overrides"]["fail_mode"] == "closed"
    assert store.settings["overrides"]["tools"]["enabled"] is False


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


_RULE = "petasos.syntactic.command.pipe-to-shell"
_OTHER = "petasos.syntactic.command.recursive-delete"


@pytest.mark.parametrize(
    ("candidate", "left"),
    [
        ({"remove": {"rules.severity_overrides": [_RULE]}}, {_OTHER: "medium"}),
        (
            {
                "overrides": {"tools": {"aliases": {"sh2": "terminal"}}},
                "remove": {"tools.aliases": ["shell2"]},
            },
            {_RULE: "low", _OTHER: "medium"},
        ),
    ],
    ids=["remove", "rename"],
)
def test_a_removed_entry_is_gone_and_everything_else_stays(
    tmp_path: Path, candidate: dict[str, Any], left: dict[str, str]
) -> None:
    """Regression for PET-309: a rule id's dots are part of its name, not a path."""
    store = Store(
        level="strict",
        overrides={
            "rules": {"severity_overrides": {_RULE: "low", _OTHER: "medium"}},
            "tools": {"aliases": {"shell2": "terminal"}},
        },
    )
    body = save_settings(
        store.settings, candidate, plugin_dir=tmp_path, write=store.write, secrets={}
    )
    aliases = {"sh2": "terminal"} if "overrides" in candidate else {"shell2": "terminal"}
    expected = {"rules": {"severity_overrides": left}, "tools": {"aliases": aliases}}
    assert store.settings["overrides"] == expected
    assert body["stored"]["overrides"] == expected
    assert store.settings["level"] == "strict"


def test_removing_the_last_entry_leaves_an_empty_mapping_with_no_override(tmp_path: Path) -> None:
    store = Store(overrides={"fail_mode": "open", "tools": {"aliases": {"shell2": "terminal"}}})
    save_settings(
        store.settings,
        {"level": "strict", "remove": {"tools.aliases": ["shell2", "never-stored"]}},
        plugin_dir=tmp_path,
        write=store.write,
        secrets={},
    )
    assert store.settings["overrides"] == {"fail_mode": "open", "tools": {"aliases": {}}}
    assert store.settings["level"] == "strict"
    from petasos.hermes.dashboard.catalog import read_settings

    row = next(
        row
        for row in read_settings(store.settings, secrets={})["settings"]
        if row["path"] == "tools.aliases"
    )
    assert row["value"] == row["inherited"] == {}
    assert row["origin"] == "default"
    assert "reset_to" not in row


def test_an_empty_saved_mapping_inherits_entries_through_repeated_removal_and_rename(
    tmp_path: Path,
) -> None:
    from petasos.config.layers import resolve
    from petasos.hermes.dashboard.catalog import read_settings
    from petasos.hermes.doctor_settings import extra_lines

    path = "rules.severity_overrides"
    inherited = "petasos.promptguard.injection"
    store = Store(role="coding", overrides={"rules": {"severity_overrides": {_RULE: "low"}}})

    def save(candidate: dict[str, Any]) -> dict[str, Any]:
        return save_settings(
            store.settings, candidate, plugin_dir=tmp_path, write=store.write, secrets={}
        )

    body = save({"remove": {path: [_RULE]}})
    assert store.settings["overrides"]["rules"]["severity_overrides"] == {}
    row = next(row for row in body["settings"] if row["path"] == path)
    assert row["value"] == row["inherited"] == {inherited: "low"}
    assert row["origin"] == "role"
    handwritten = {"role": "coding", "overrides": {"rules": {"severity_overrides": {}}}}
    assert read_settings(handwritten, secrets={})["settings"] == body["settings"]
    assert extra_lines(resolve(store.settings)) == extra_lines(resolve({"role": "coding"}))
    body = save({"remove": {path: [inherited]}})
    row = next(row for row in body["settings"] if row["path"] == path)
    assert row["origin"] == "role"
    body = save(
        {
            "remove": {path: [inherited]},
            "overrides": {"rules": {"severity_overrides": {_OTHER: "medium"}}},
        }
    )
    row = next(row for row in body["settings"] if row["path"] == path)
    assert row["value"] == {inherited: "low", _OTHER: "medium"}


def test_removing_an_entry_from_an_absent_setting_does_not_store_null(tmp_path: Path) -> None:
    store = Store(overrides={})
    body = save_settings(
        store.settings,
        {"remove": {"tools.aliases": ["shell2"]}},
        plugin_dir=tmp_path,
        write=store.write,
        secrets={},
    )
    assert store.settings == {"overrides": {}}
    assert body["valid"] is True


def test_a_failed_removal_leaves_the_settings_as_they_were(tmp_path: Path) -> None:
    store = Store(level="balanced", overrides={"tools": {"aliases": {"shell2": "terminal"}}})
    before = deepcopy(store.settings)
    writes = 0

    def fails_second(values: Any, plugin_dir: Path) -> None:
        nonlocal writes
        writes += 1
        if writes == 2:
            raise OSError("disk full")
        store.write(values, plugin_dir)

    with pytest.raises(ApiError):
        save_settings(
            store.settings,
            {"level": "strict", "remove": {"tools.aliases": ["shell2"]}},
            plugin_dir=tmp_path,
            write=fails_second,
            secrets={},
        )
    assert store.settings == before


@pytest.mark.parametrize(
    ("remove", "code"),
    [
        ({"rules.suppress": ["x"]}, "invalid_path"),
        ({"rules": ["severity_overrides"]}, "invalid_path"),
        ({"tools.aliases": "shell2"}, "invalid_input"),
        (["tools.aliases"], "invalid_input"),
    ],
)
def test_only_entries_of_a_mapping_can_be_removed(tmp_path: Path, remove: Any, code: str) -> None:
    store = Store(overrides={"tools": {"aliases": {"shell2": "terminal"}}})
    before = deepcopy(store.settings)
    with pytest.raises(ApiError) as caught:
        save_settings(
            store.settings, {"remove": remove}, plugin_dir=tmp_path, write=store.write, secrets={}
        )
    assert caught.value.code == code
    assert store.settings == before


def test_a_locked_entry_cannot_be_removed(tmp_path: Path) -> None:
    store = Store(overrides={"tools": {"aliases": {"shell2": "terminal", "own": "terminal"}}})
    lock = frozenset({"plugins.entries.petasos.settings.overrides.tools.aliases.shell2"})

    def remove(name: str) -> None:
        save_settings(
            store.settings,
            {"remove": {"tools.aliases": [name]}},
            plugin_dir=tmp_path,
            write=store.write,
            secrets={},
            managed=lock,
        )

    with pytest.raises(ApiError) as caught:
        remove("shell2")
    assert caught.value.code == "managed"
    remove("own")
    assert store.settings["overrides"] == {"tools": {"aliases": {"shell2": "terminal"}}}


@pytest.mark.parametrize("failure_at", ["mapping", "later"])
@pytest.mark.parametrize("restore_failure", [None, "clear", "snapshot"])
def test_failed_rename_restores_exact_mapping(
    tmp_path: Path, failure_at: str, restore_failure: str | None
) -> None:
    store = Store(
        level="balanced",
        overrides={"tools": {"aliases": {"shell": "terminal"}}, "fail_mode": "closed"},
    )
    before = deepcopy(store.settings)
    failed = False

    def write(values: Any, plugin: Path) -> None:
        nonlocal failed
        aliases = values.get("overrides", {}).get("tools", {}).get("aliases")
        if failed and (
            (restore_failure == "clear" and aliases == [])
            or (restore_failure == "snapshot" and aliases == {"shell": "terminal"})
        ):
            raise OSError("rollback failed")
        store.write(values, plugin)
        if not failed and (
            (failure_at == "mapping" and aliases == {"one": "terminal"})
            or (failure_at == "later" and "level" in values)
        ):
            failed = True
            raise OSError("failed after saving")

    with pytest.raises(ApiError) as caught:
        save_settings(
            before,
            {
                "level": "strict",
                "overrides": {"tools": {"aliases": {"one": "terminal"}}},
                "remove": {"tools.aliases": ["shell"]},
            },
            plugin_dir=tmp_path,
            write=write,
            secrets={},
        )
    assert caught.value.code == ("restore_failed" if restore_failure else "write_failed")
    if restore_failure is None:
        assert store.settings["overrides"] == before["overrides"]
