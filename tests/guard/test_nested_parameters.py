"""A command or a path inside a structure is read like one beside the others."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest

from petasos.guard import bounds
from petasos.guard.bounds import _TOO_LONG, _WORD_BUDGET
from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit

_CHANGE = "hermes plugins disable petasos"


def _hit(tmp_path: Path, tool: str, params: dict[str, object]) -> GuardrailHit | None:
    home = tmp_path / "hermes"
    config = str(home / "config.yaml")
    return recognize(
        tool,
        params,
        protected=(config,),
        surface=hermes_surface((config,), roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path / "account")},
        cwd=str(tmp_path),
    )


@pytest.mark.parametrize(
    "params",
    [
        {"payload": {"command": _CHANGE}},
        {"steps": [{"command": "ls"}, {"command": _CHANGE}]},
        {"steps": ({"run": [{"cmd": _CHANGE.split()}]},)},
        {"command": "ls", "then": {"command": _CHANGE}},
        # The value under the name of a command may be a structure itself.
        {"payload": {"command": {"text": _CHANGE}}},
        {"command": {"text": _CHANGE}},
        {"command": {"run": {"steps": [{"text": "ls"}, {"text": _CHANGE}]}}},
        {"command": [["ls"], _CHANGE.split()]},
        {"command": ["ls", _CHANGE]},
        {"command": [*_CHANGE.split(), 5]},
        {"command": [{"text": _CHANGE}, 5, None]},
    ],
)
def test_a_command_inside_a_structure(tmp_path: Path, params: dict[str, object]) -> None:
    hit = _hit(tmp_path, "terminal", params)
    assert hit is not None and hit.kind == "plugin"


@pytest.mark.parametrize("tool", ["patch", "write_file", "mcp_files_edit"])
def test_a_path_inside_a_structure(tmp_path: Path, tool: str) -> None:
    config = str(tmp_path / "hermes" / "config.yaml")
    other = str(tmp_path / "work" / "config.yaml")
    structures: list[dict[str, object]] = [
        {"edits": [{"path": other}, {"path": config}]},
        {"change": {"file": {"file_path": config}}},
        {"path": [other, config]},
        {"path": {"name": config}},
        {"change": {"path": {"to": [{"name": other}, {"name": config}]}}},
        {"path": [other, 5, {"name": [config]}]},
    ]
    for held in structures:
        assert _hit(tmp_path, tool, held) is not None, held
    assert _hit(tmp_path, tool, {"edits": [{"path": other, "new": config}]}) is None


def test_a_path_in_the_task_of_a_helper_is_no_change(tmp_path: Path) -> None:
    config = str(tmp_path / "hermes" / "config.yaml")
    assert _hit(tmp_path, "delegate_task", {"tasks": [{"goal": "read", "path": config}]}) is None


@pytest.mark.parametrize(
    "params",
    [
        {"payload": {"command": "git status"}},
        {"steps": [{"command": "ls"}, {"command": "hermes plugins list"}]},
        # Only what is under the name of a command is one.
        {"command": "ls", "why": {"note": _CHANGE}},
        {"command": "ls", "labels": [_CHANGE]},
        {"payload": {"command": 5}},
        {"command": {"on": True, "after": None, "times": [1, 2.5]}},
        {"command": {"text": "git status", "times": 2}},
        {"command": {}, "code": []},
        {"command": {"path": 5, "text": ["sleep", 5]}},
    ],
)
def test_an_ordinary_structure_is_quiet(tmp_path: Path, params: dict[str, object]) -> None:
    assert _hit(tmp_path, "terminal", params) is None


def test_a_structure_that_holds_itself_ends(tmp_path: Path) -> None:
    loop: dict[str, object] = {"command": "ls"}
    loop["again"] = [loop]
    assert _hit(tmp_path, "terminal", loop) is None
    loop["command"] = {"text": "ls", "loop": loop}
    assert _hit(tmp_path, "terminal", loop) is None
    loop["path"] = [loop]
    assert _hit(tmp_path, "write_file", loop) is None


def test_a_command_under_many_names_of_commands_is_read_once(tmp_path: Path) -> None:
    deep: object = "ls"
    for _ in range(300):
        deep = {"command": deep}
    assert _hit(tmp_path, "terminal", {"command": deep}) is None


@pytest.mark.parametrize("key", ["metadata", "command", "path"])
def test_a_large_structure_is_not_allowed_unread(tmp_path: Path, key: str) -> None:
    class Counted(list[object]):
        visited = 0

        def __iter__(self) -> Iterator[object]:
            for item in super().__iter__():
                self.visited += 1
                yield item

    values = Counted([None] * (_WORD_BUDGET * 2))
    hit = _hit(tmp_path, "write_file" if key == "path" else "terminal", {key: values})
    assert hit is not None and hit.kind == "unread" and hit.target == _TOO_LONG
    assert values.visited <= _WORD_BUDGET


def test_a_deep_structure_is_not_allowed_unread(tmp_path: Path) -> None:
    value: object = {"command": "git status"}
    for _ in range(_WORD_BUDGET * 2):
        value = {"metadata": value}
    hit = _hit(tmp_path, "terminal", {"metadata": value})
    assert hit is not None and hit.kind == "unread" and hit.target == _TOO_LONG


def test_structural_traversal_checks_the_reading_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0.0
    monkeypatch.setattr(bounds, "_MOST_SECONDS", 5.0)

    class Delayed(list[object]):
        visited = 0

        def __iter__(self) -> Iterator[object]:
            nonlocal now
            for item in super().__iter__():
                self.visited += 1
                if self.visited == 10:
                    now = bounds._MOST_SECONDS + 1
                yield item

    monkeypatch.setattr(time, "monotonic", lambda: now)
    values = Delayed([None] * 1000)
    hit = _hit(tmp_path, "terminal", {"metadata": values})
    assert hit is not None and hit.kind == "unread" and hit.target == _TOO_LONG
    assert values.visited < len(values)


def test_structure_and_command_reading_share_the_budget(tmp_path: Path) -> None:
    params: dict[str, object] = {
        "metadata": [None] * (_WORD_BUDGET - 100),
        "command": "hermes plugins list; " * 100,
    }
    hit = _hit(tmp_path, "terminal", params)
    assert hit is not None and hit.kind == "unread" and hit.target == _TOO_LONG


@pytest.mark.parametrize("command", ["git status", _CHANGE])
def test_an_ordinary_nested_call_keeps_the_flat_answer(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, "terminal", {"payload": {"command": {"text": command}}}) == _hit(
        tmp_path, "terminal", {"command": command}
    )
