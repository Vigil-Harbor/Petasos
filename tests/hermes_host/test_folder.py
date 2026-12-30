"""Real Hermes: a relative path counts from the folder an earlier call moved to."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import _sandbox_version, requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "folder_harness.py"
_TOOLS = Path(__file__).resolve().parents[1] / "guard" / "hermes_tools.json"


def test_a_folder_reached_in_an_earlier_call_counts(installed: Sandbox) -> None:
    report = call(installed, {}, harness=_HARNESS, timeout=180)
    home, turns = report["home"], report["turns"]
    for name, turn in turns.items():
        print(name, json.dumps(turn, indent=1))
    ours = {
        name: [any(said.startswith("Petasos asks") for said in seen["asked"]) for seen in calls]
        for name, calls in ((name, turn["calls"]) for name, turn in turns.items())
    }
    assert ours == {
        "plain": [False, False, True],
        "chat_moves": [False],
        "chat_next_turn": [True],
        "typed": [False, False, True, True],
    }
    # The folder is Hermes's own record: known, and the home once the shell is there.
    assert turns["plain"]["folders"][0] not in ("", home)
    assert turns["plain"]["folders"][2] == home
    assert turns["chat_next_turn"]["folders"] == [home]
    # The hook runs with the chat's key, or with the task's when there is no chat.
    assert set(turns["plain"]["keys"]) == {"task True"}
    assert set(turns["chat_next_turn"]["keys"]) == {"agent:main:petasos-folder-test"}
    assert (Path(home) / "plugins" / "petasos").is_dir()


def test_the_folder_harness_uses_recorded_tools(installed: Sandbox) -> None:
    recorded = json.loads(_TOOLS.read_text(encoding="utf-8"))
    version = ".".join(map(str, _sandbox_version() or ()))
    if version not in recorded:
        pytest.skip(f"the tools of Hermes {version} are not recorded")
    report = call(installed, {}, harness=_HARNESS, timeout=180)
    assert set(report["tools"]) <= set(recorded[version])
