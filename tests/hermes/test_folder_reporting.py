"""Folder assertions and the optional host-tool inventory report independently."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.hermes_host import test_folder as folder_tests
from tests.hermes_host.client import Sandbox

if TYPE_CHECKING:
    from pathlib import Path


def _report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sandbox:
    home = tmp_path / "home"
    (home / "plugins" / "petasos").mkdir(parents=True)
    report = {
        "home": str(home),
        "tools": ["terminal"],
        "turns": {
            "plain": {
                "calls": [{"asked": []}, {"asked": []}, {"asked": ["Petasos asks"]}],
                "folders": [str(tmp_path / "work"), str(home), str(home)],
                "keys": ["task True"],
            },
            "chat_moves": {"calls": [{"asked": []}]},
            "chat_next_turn": {
                "calls": [{"asked": ["Petasos asks"]}],
                "folders": [str(home)],
                "keys": ["agent:main:petasos-folder-test"],
            },
            "typed": {
                "calls": [
                    {"asked": []},
                    {"asked": []},
                    {"asked": ["Petasos asks"]},
                    {"asked": ["Petasos asks"]},
                ],
            },
        },
    }
    tools = tmp_path / "tools.json"
    tools.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(folder_tests, "_TOOLS", tools)
    monkeypatch.setattr(folder_tests, "_sandbox_version", lambda: (1, 1, 2))
    monkeypatch.setattr(folder_tests, "call", lambda *args, **kwargs: report)
    return Sandbox(tmp_path, home)


def test_passed_folder_assertions_do_not_skip_for_an_unrecorded_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = _report(tmp_path, monkeypatch)
    try:
        folder_tests.test_a_folder_reached_in_an_earlier_call_counts(installed)
    except pytest.skip.Exception:
        pytest.fail("passed folder behaviour was reported as skipped for its inventory")


def test_an_unrecorded_tool_inventory_skips_before_calling_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = _report(tmp_path, monkeypatch)

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("an unrecorded inventory must skip without calling the host")

    monkeypatch.setattr(folder_tests, "call", unexpected)
    with pytest.raises(pytest.skip.Exception, match="the tools of Hermes 1.1.2 are not recorded"):
        folder_tests.test_the_folder_harness_uses_recorded_tools(installed)
