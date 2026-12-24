"""A call that changes two kinds of thing says so. Nothing here is run."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.config.sections import PetasosConfig
from petasos.guard.bounds import _TOO_LONG, _UNREAD
from petasos.guard.guard import ToolCallGuard
from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface
from petasos.pipeline import Pipeline
from petasos.session.frequency import FrequencyTracker

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit

_SETTINGS = "petasos config set a b"
_PLUGIN = "hermes plugins disable petasos"
_PACKAGE = "pip uninstall -y petasos"


def _changes(tmp_path: Path, command: str) -> list[GuardrailHit]:
    """``@`` stands for the folder that holds the Hermes home and the package."""
    home = tmp_path / "hermes"
    home.mkdir(exist_ok=True)
    config = str(home / "config.yaml")
    protected = (config, str(home / "plugins" / "petasos"))
    others: list[GuardrailHit] = []
    first = recognize(
        "terminal",
        {"command": command.replace("@", tmp_path.as_posix())},
        protected=protected,
        surface=hermes_surface(protected, roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(tmp_path / "work"),
        also=others,
    )
    return others if first is None else [first, *others]


@pytest.mark.parametrize(
    ("command", "kinds"),
    [
        (_SETTINGS, ["settings"]),
        (f"{_SETTINGS}; petasos config set c d", ["settings"]),
        (f"{_SETTINGS}; {_PLUGIN}", ["settings", "plugin"]),
        (f"{_PLUGIN} && {_SETTINGS}", ["plugin", "settings"]),
        (f"{_PACKAGE}; {_SETTINGS}; {_PLUGIN}", ["package", "settings", "plugin"]),
        (f"sh -c '{_SETTINGS}; {_PLUGIN}'", ["settings", "plugin"]),
        (f"a=hermes; $a plugins disable petasos; {_SETTINGS}", ["plugin", "settings"]),
        # One change that matches a general rule too, and one folder that holds many kinds.
        ("petasos config set enabled false", ["switch"]),
        (f"petasos config set enabled false; {_SETTINGS}", ["switch", "settings"]),
        ("rm -r @/hermes", ["whole"]),
        (f"rm -r @/hermes; mv @/hermes @/old; {_PLUGIN}", ["whole", "plugin"]),
        ("echo x > @/hermes/config.yaml; rm -r @/hermes", ["files", "whole"]),
        # Which home a command uses is said beside what it does there.
        ("export HERMES_HOME=/x HERMES_SAFE_MODE=1", ["plugin", "profile"]),
        ("export HERMES_HOME=/x > @/hermes/config.yaml", ["files", "profile"]),
        (f"HERMES_HOME=/x {_PLUGIN}", ["plugin", "profile"]),
        ("hermes -p work chat", ["profile"]),
        # Two kinds in one command.
        ("rm @/pkg/petasos/x @/hermes/config.yaml", ["package", "files"]),
        (f"timeout 5 {_PLUGIN} > @/hermes/config.yaml", ["plugin", "files"]),
    ],
)
def test_the_first_change_of_each_kind_is_reported(
    tmp_path: Path, command: str, kinds: list[str]
) -> None:
    assert sorted(hit.kind for hit in _changes(tmp_path, command)) == sorted(kinds)


@pytest.mark.parametrize(
    ("command", "question"),
    [
        (f"sh -c '$x'; {_SETTINGS}", _UNREAD),
        (f"{_SETTINGS}; echo $x | sh", _UNREAD),
        ("cd a; cd ..; " * 400 + _SETTINGS, _TOO_LONG),
    ],
    ids=["before", "after", "long"],
)
def test_a_part_that_was_not_read_is_reported_beside_a_change(
    tmp_path: Path, command: str, question: str
) -> None:
    targets = [hit.target for hit in _changes(tmp_path, command)]
    assert targets == ["petasos config set", question]


async def test_the_guard_passes_every_kind_on(tmp_path: Path) -> None:
    config = PetasosConfig()
    owned = str(tmp_path / "hermes" / "config.yaml")
    guard = ToolCallGuard(
        Pipeline(config=config),
        FrequencyTracker(config),
        config,
        protected_paths=lambda: [owned],
        guardrail_surface=lambda: hermes_surface([owned], roots=[str(tmp_path / "hermes")]),
    )
    command = f"{_SETTINGS}; {_PLUGIN}; sh -c '$x'"
    result = await guard.evaluate("terminal", {"command": command}, "s")
    assert result.guardrail_kind == "settings"
    assert result.guardrail_also == (("plugin", "hermes plugins disable"), ("unread", _UNREAD))
    alone = await guard.evaluate("terminal", {"command": _SETTINGS}, "s")
    assert alone.guardrail_also == ()
