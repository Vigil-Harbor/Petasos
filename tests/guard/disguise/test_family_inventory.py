"""Track the families a platform keeps independently of every guard verdict."""

from __future__ import annotations

import json
import os
import warnings
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.guard.disguise import generate as generator
from tests.guard.disguise import report

if TYPE_CHECKING:
    from collections.abc import Mapping

_RECORD = Path(__file__).with_name("family-inventory.json")
_PLATFORMS = ("windows", "posix", "darwin")


def _inventory(statuses: Mapping[str, str]) -> dict[str, list[str]]:
    unknown = sorted(
        name for name, status in statuses.items() if status not in {"pass", "fail", "skip"}
    )
    assert not unknown, f"unrecognised twin status: {unknown}"
    return {
        "kept": sorted(name for name, status in statuses.items() if status != "fail"),
        "excluded": sorted(name for name, status in statuses.items() if status == "fail"),
        "not_run": sorted(name for name, status in statuses.items() if status == "skip"),
    }


def _recorded(path: Path, platform: str) -> dict[str, list[str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    found = payload.get(platform)
    if found is None:
        pytest.skip(f"family inventory for {platform} is unrecorded; record it on that platform")
    assert isinstance(found, dict), f"invalid family inventory for {platform}"
    result: dict[str, list[str]] = {}
    for key in ("kept", "excluded", "not_run"):
        names = found.get(key)
        assert isinstance(names, list) and all(isinstance(name, str) for name in names)
        result[key] = names
    assert not set(result["kept"]) & set(result["excluded"])
    assert set(result["not_run"]) <= set(result["kept"])
    return result


def _record(path: Path, platform: str, inventory: dict[str, list[str]]) -> None:
    payload = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for name in _PLATFORMS:
        payload.setdefault(name, None)
    payload[platform] = inventory
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _assert_inventory(actual: dict[str, list[str]], expected: dict[str, list[str]]) -> None:
    known = set(expected["kept"]) | set(expected["excluded"])
    seen = set(actual["kept"]) | set(actual["excluded"])
    missing = sorted(known - seen)
    added = sorted(seen - known)
    lost = sorted(set(expected["kept"]) - set(actual["kept"]))
    gained = sorted(set(actual["kept"]) - set(expected["kept"]))
    assert not (missing or added or lost or gained), (
        f"family inventory changed: missing={missing}, added={added}, "
        f"newly excluded={lost}, newly kept={gained}"
    )


def _current_inventory() -> dict[str, list[str]]:
    """The twins and the generator must describe the same kept families."""
    actual = _inventory(dict(generator.family_statuses()))
    kept = generator._kept_families()
    lost = sorted(set(actual["kept"]) - kept)
    added = sorted(kept - set(actual["kept"]))
    assert not (lost or added), (
        f"generator family inventory changed: missing={lost}, added={added}"
    )
    return actual


def test_family_inventory_matches_the_record() -> None:
    from tests.guard.disguise.twins import family_names

    platform = report.platform_name()
    recording = os.environ.get("PETASOS_RECORD_FAMILY_INVENTORY") == "1"
    # An unrecorded platform reports that fact without running twins for an absent record.
    expected = None if recording else _recorded(_RECORD, platform)
    statuses = dict(generator.family_statuses())
    missing = sorted(set(family_names()) - statuses.keys())
    added = sorted(statuses.keys() - set(family_names()))
    assert not (missing or added), f"twin inventory changed: missing={missing}, added={added}"
    actual = _current_inventory()
    if recording:
        _record(_RECORD, platform, actual)
        expected = _recorded(_RECORD, platform)
    assert expected is not None
    _assert_inventory(actual, expected)
    if actual["not_run"]:
        warnings.warn(
            pytest.PytestWarning(f"twins not run on {platform}: {actual['not_run']}"),
            stacklevel=1,
        )


@pytest.mark.parametrize("status", ["fail", "missing"])
def test_a_family_cannot_disappear_without_changing_a_verdict(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    from tests.guard.disguise import twins

    rows = [twins.TwinResult("plain", "pass")]
    if status != "missing":
        rows.append(twins.TwinResult("base64-sh", status))
    expected = _inventory({"plain": "pass", "base64-sh": "pass"})
    monkeypatch.setattr(twins, "run_all", lambda root: tuple(rows))
    generator.family_statuses.cache_clear()
    try:
        actual = _inventory(dict(generator.family_statuses()))
        assert generator._kept_families() == frozenset({"plain"})
        with pytest.raises(AssertionError, match="base64-sh"):
            _assert_inventory(actual, expected)
    finally:
        generator.family_statuses.cache_clear()


def test_a_known_unavailable_family_stays_in_the_inventory() -> None:
    actual = _inventory({"plain": "pass", "optional": "fail"})
    assert actual["excluded"] == ["optional"]
    _assert_inventory(actual, actual)
    with pytest.raises(AssertionError, match="optional"):
        _assert_inventory(_inventory({"plain": "pass"}), actual)


def test_a_generator_cannot_drop_a_passing_family(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        generator, "family_statuses", lambda: (("plain", "pass"), ("base64-sh", "pass"))
    )
    monkeypatch.setattr(generator, "_kept_families", lambda: frozenset({"plain"}))
    with pytest.raises(AssertionError, match="base64-sh"):
        _current_inventory()


def test_a_twin_that_could_not_run_is_reported_and_kept() -> None:
    actual = _inventory({"plain": "pass", "unfinished": "skip"})
    assert actual == {
        "kept": ["plain", "unfinished"],
        "excluded": [],
        "not_run": ["unfinished"],
    }


@pytest.mark.parametrize("platform", _PLATFORMS)
def test_an_unrecorded_platform_is_reported(tmp_path: Path, platform: str) -> None:
    path = tmp_path / "family-inventory.json"
    path.write_text(json.dumps(dict.fromkeys(_PLATFORMS)), encoding="utf-8")
    with pytest.raises(
        pytest.skip.Exception, match=f"family inventory for {platform} is unrecorded"
    ):
        _recorded(path, platform)


@pytest.mark.parametrize("platform", _PLATFORMS)
def test_recording_preserves_other_platforms(tmp_path: Path, platform: str) -> None:
    path = tmp_path / "family-inventory.json"
    before = {name: _inventory({name: "pass", "optional": "fail"}) for name in _PLATFORMS}
    path.write_text(json.dumps(before), encoding="utf-8")
    actual = _inventory({"plain": "pass"})
    _record(path, platform, actual)
    assert _recorded(path, platform) == actual
    for name in _PLATFORMS:
        if name != platform:
            assert _recorded(path, name) == before[name]
