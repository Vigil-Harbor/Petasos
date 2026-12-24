"""Recognition does a bounded amount of work, counted rather than timed.

The costly part of reading a command is looking at the disk for each path it
may name. These tests count those looks, so a loaded machine cannot fail them.
Every command is a guard input only: nothing is run.
"""

from __future__ import annotations

import os
import random
import sys
import tracemalloc
from typing import TYPE_CHECKING

import pytest

from petasos import Approve, Enforcer, Secrets, ToolCall, resolve
from petasos.enforce.types import ApprovalGrant, CommandJudge, HostInfo, SettingsSnapshot
from petasos.guard import paths
from petasos.guard.bounds import _PATH_BUDGET, _TOO_LONG, _Work
from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit

_GROUP = "{a,b,c,d,e,f,g,h}"
# Each reading of a word costs at least 17 characters of the path budget, and
# is tried against the working directory, HERMES_HOME and HOME. On Windows the
# shell joins a relative path in its own way, which can double them. The last
# look for each path is at the first thing that is missing.
_MOST_LOOKS = _PATH_BUDGET // 17 * 6


@pytest.fixture
def looks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    look = paths._look

    def counted(path: str) -> str | None:
        seen.append(path)
        return look(path)

    monkeypatch.setattr(paths, "_look", counted)
    return seen


def _hit(tmp_path: Path, command: str) -> GuardrailHit | None:
    home = tmp_path / "hermes"
    work = tmp_path / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    config = str(home / "config.yaml")
    return recognize(
        "terminal",
        {"command": command},
        protected=(config,),
        surface=hermes_surface((config,), roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(work),
    )


def _words(count: int, word: str) -> str:
    return "touch " + " ".join(word.replace("#", str(n)) for n in range(count))


@pytest.mark.parametrize(
    "command",
    [
        _words(1200, f"x#/{_GROUP}/{_GROUP}"),
        _words(1200, f"#{_GROUP}{_GROUP}"),
        "; ".join(f"rm x{n}/{_GROUP}/{_GROUP}" for n in range(1200)),
        _words(1200, f"/srv/#{_GROUP}{_GROUP}"),
    ],
    ids=["folders", "names", "commands", "absolute"],
)
def test_many_brace_groups_end_in_a_question(
    tmp_path: Path, looks: list[str], command: str
) -> None:
    hit = _hit(tmp_path, command)
    assert hit is not None and hit.target == _TOO_LONG
    assert len(looks) <= _MOST_LOOKS


def test_a_repeated_word_is_looked_up_once(tmp_path: Path, looks: list[str]) -> None:
    command = f"touch {_GROUP}/{_GROUP}"
    assert _hit(tmp_path, command) is None
    once = len(looks)
    looks.clear()
    assert _hit(tmp_path, "; ".join([command] * 500)) is None
    assert len(looks) == once


def test_nothing_is_looked_up_beneath_a_missing_folder(tmp_path: Path, looks: list[str]) -> None:
    assert _hit(tmp_path, "touch " + " ".join(f"none/{n}/x" for n in range(2000))) is None
    # The folders above, and ``none`` in the three folders a name is read in.
    assert len(looks) <= len(tmp_path.parts) + 2 + 3


@pytest.mark.parametrize(
    "command",
    [
        "mkdir -p src/{api,web,cli}/{tests,docs}",
        "touch pkg/{a,b,c,d}/__init__.py && git add pkg",
        "cp -r " + " ".join(f"assets/img{n}.png" for n in range(3000)) + " build/",
        "for f in {1..9}; do echo $f; done",
    ],
    ids=["folders", "files", "long", "range"],
)
def test_ordinary_long_and_brace_commands_do_not_ask(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize("fail_mode", ["open", "degraded", "closed"])
def test_a_person_is_asked_whatever_the_failure_policy(tmp_path: Path, fail_mode: str) -> None:
    """A command too long to inspect is a question, not a failed check."""
    home = tmp_path / "hermes"
    home.mkdir()
    config = str(home / "config.yaml")
    resolved = resolve({"overrides": {"fail_mode": fail_mode}})
    snapshot = SettingsSnapshot(
        armed=True, config=resolved.config, secrets=Secrets(), token="example"
    )
    host = HostInfo(
        approve_directive=True,
        approval_grant=lambda: ApprovalGrant(),
        command_judge=lambda _command: CommandJudge.PERSON,
        protected_paths=lambda: frozenset({config}),
        guardrail_surface=lambda: hermes_surface((config,), roots=(str(home),)),
    )
    enforcer = Enforcer(
        lambda: snapshot, host=host, registry=(), spool_path=str(tmp_path / "events.jsonl")
    )
    try:
        enforcer.start()
        assert enforcer.settle(30)
        command = _words(1200, f"x#/{_GROUP}/{_GROUP}")
        decision = enforcer.tool_call(
            ToolCall(tool="terminal", args={"command": command}, session="s")
        )
    finally:
        enforcer.close()
    assert isinstance(decision, Approve)


def _link(place: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target, target_is_directory=True)


def test_the_walk_leads_where_the_system_does(tmp_path: Path) -> None:
    """Shared looks give the answer a separate resolution of each path gives."""
    for name in ("a/b/c", "d/e", "f"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "a" / "file").write_text("")
    _link(tmp_path / "a" / "out", tmp_path / "d")
    _link(tmp_path / "d" / "back", tmp_path / "a" / "b")
    _link(tmp_path / "f" / "chain", tmp_path / "a" / "out")
    gone = tmp_path / "gone"
    gone.mkdir()
    _link(tmp_path / "f" / "dangling", gone)
    gone.rmdir()
    names = ["a", "b", "c", "d", "e", "f", "out", "back", "chain", "dangling", "file", "no", ".."]
    names += ["file.", "no.", "b "]
    pick = random.Random(307)
    places: dict[str, str | None] = {}
    targets: dict[str, str | None] = {}
    work = _Work()
    for _ in range(1500):
        tail = [pick.choice(names) for _ in range(pick.randint(1, 7))]
        written = paths._clean(os.path.join(str(tmp_path), *tail))
        leads = paths._leads(written, places, work)
        # Windows takes a dot at the end of a name away even where nothing stands,
        # and may answer with the long form of a path (``\\\\?\\``) for a name with a blank.
        system = os.path.abspath(written) if os.name == "nt" else written
        assert leads == paths._resolved(system).removeprefix("\\\\?\\"), written
        crossed = paths._links_crossed(written, leads, places, targets, work)
        assert crossed == paths._links_crossed(written, leads, {}, {}, work), written


@pytest.mark.parametrize(
    "part", ["-exec x ", "-exec ag ", "-exec git grep ", "-exec env x ", "-execdir x "]
)
def test_find_pays_for_each_command_before_copying_it(tmp_path: Path, part: str) -> None:
    """Each ``-exec`` is read to the end of the line, so the copies are what grows."""

    def held(times: int) -> int:
        tracemalloc.start()
        try:
            _hit(tmp_path, "find . " + part * times)
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    held(1)
    # Copying every suffix first takes over seven times the memory for four times the text.
    assert held(400) < 4 * held(100)


@pytest.mark.parametrize("part", ["-exec x ", "-execdir x "])
def test_the_flags_of_a_command_are_read_once_for_all_its_words(tmp_path: Path, part: str) -> None:
    """Each of these is read to the end of the line, so twice the text is four times the work."""

    def calls(times: int) -> int:
        made = 0

        def count(_frame: object, event: str, _arg: object) -> None:
            nonlocal made
            made += event in {"call", "c_call"}

        before = sys.getprofile()
        sys.setprofile(count)
        try:
            _hit(tmp_path, "find . " + part * times)
        finally:
            sys.setprofile(before)
        return made

    calls(1)
    # Reading every flag again for each word takes more than five times the calls.
    assert calls(100) < 4.5 * calls(50)
