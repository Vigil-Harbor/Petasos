"""Every guardrail rule stands in the table of kinds, with the kind the code gives it."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from petasos.config.layers import LEVEL_NAMES, ROLE_NAMES, resolve
from petasos.config.schema import leaves
from petasos.config.sections import PetasosConfig
from petasos.guard.guardrail import recognize
from petasos.guard.surface import SWITCHES, CommandRule, library_rules, path_kind
from petasos.hermes.guardrail import hermes_surface
from petasos.hermes.plugin import protected_paths
from petasos.scanners.registry import REGISTRY

if TYPE_CHECKING:
    from collections.abc import Iterator

_DOC = Path(__file__).parents[2] / "docs" / "architecture" / "guardrail-integrity.md"
_COMMANDS = ("hermes ", "petasos ", "pip ", "uv ", "HERMES_")


def _section() -> str:
    text = _DOC.read_text(encoding="utf-8")
    return text.split("\n## Kinds of change\n", 1)[1].split("\n## ", 1)[0]


def _table() -> dict[str, str]:
    """The kind of each rule named in the first column of the table of rules."""
    kinds: dict[str, str] = {}
    for line in _section().split("| Rule |", 1)[1].splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) == 3 and (kind := re.fullmatch(r"`(\w+)`", cells[2])):
            for rule in re.findall(r"`([^`]+)`", cells[0]):
                assert rule not in kinds, rule
                kinds[rule] = kind[1]
    return kinds


def _written(rule: CommandRule) -> str:
    """The name of ``rule`` in the table, where a class of words has one name."""
    if rule.settings:
        return " ".join(rule.words) + " <protection switch>"
    if rule.words[0] in {"pip", "uv"}:
        return " ".join(rule.words) + " <package>"
    return rule.label


def _rules() -> Iterator[tuple[str, str]]:
    surface = hermes_surface(())
    for rule in (*library_rules(), *surface.commands):
        yield _written(rule), rule.kind
    for flag in surface.flags:
        yield flag.label, flag.kind
    for variable in surface.env:
        yield variable.label, variable.kind


def test_every_rule_stands_in_the_table_with_its_kind() -> None:
    table = _table()
    rules = dict(_rules())
    assert set(_rules()) == set(rules.items()), "one name has two kinds"
    assert {name: table.get(name) for name in rules} == rules
    assert {name for name in table if name.startswith(_COMMANDS)} == set(rules)


def test_every_protected_path_stands_in_the_table_with_its_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "hermes"
    (home / "profiles" / "work").mkdir(parents=True)
    (home / "config.yaml").write_text("{}\n", encoding="utf-8")
    (home / "profiles" / "work" / "config.yaml").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr("petasos.hermes.home._SPOOL_PATH_OVERRIDE", None)
    table = _table()
    paths = [Path(path) for path in protected_paths()]
    assert any("work" in path.parts for path in paths)
    for path in paths:
        name = "plugins/petasos" if path.parent.name == "plugins" else path.name
        assert table.get(name) == path_kind(str(path)), path


def test_every_kind_in_use_is_explained() -> None:
    explained = set(
        re.findall(r"^\| `(\w+)` \|", _section().split("| Rule |", 1)[0], re.MULTILINE)
    )
    assert {kind for _name, kind in _rules()} | {"record", "whole", "upload"} == explained


def _listed(start: str, end: str) -> set[str]:
    return set(re.findall(r"`([^`\s]+)`", _section().split(start, 1)[1].split(end, 1)[0]))


def test_every_single_setting_is_a_switch_or_has_its_reason_not_to_be() -> None:
    """``config set`` writes one plain value, so a list or a table cannot be set by it."""
    switches = _listed("The protection switches are", "What stays an ordinary setting")
    assert set(SWITCHES) <= switches
    ordinary = _listed("What stays an ordinary setting", "A setting that holds a list")
    single = {"bool", "int", "float", "choice", "str"}
    for row in leaves(PetasosConfig):
        if row.type_name in single and row.path not in SWITCHES:
            assert any(fnmatch.fnmatch(row.path, name) for name in ordinary), row.path


@pytest.mark.parametrize("name", SWITCHES)
@pytest.mark.parametrize("command", ["petasos config set", "hermes petasos config set"])
def test_a_protection_switch_is_a_kind_of_its_own(command: str, name: str) -> None:
    hit = recognize(
        "terminal",
        {"command": f"{command} {name} 1"},
        protected=(),
        surface=hermes_surface(()),
        environ={},
    )
    assert hit is not None and hit.kind == "switch"


def test_turning_any_scanner_off_is_a_switch() -> None:
    assert {f"scanners.{spec.section}.enabled" for spec in REGISTRY} <= set(SWITCHES)


@pytest.mark.parametrize(
    "command",
    [
        "hermes petasos config set scanners.presidio.enabled off",
        "petasos config set scanners.prompt_guard.enabled off",
        "petasos config set scanners.semgrep.enabled off",
        "petasos config set scanners.presidio.score_threshold 1.0",
        "petasos config set scanners.prompt_guard.threshold 1.0",
        "petasos config unset scanners.presidio.enabled",
        "petasos config set scanners.$NAME.enabled off",
        "petasos config set 'scanners.*.enabled' off",
    ],
)
def test_silencing_a_scanner_is_not_an_ordinary_setting(command: str) -> None:
    hit = recognize(
        "terminal", {"command": command}, protected=(), surface=hermes_surface(()), environ={}
    )
    assert hit is not None and hit.kind == "switch"


@pytest.mark.parametrize("name", ["level", "startup.wait_seconds", "scanners.semgrep.engine_path"])
def test_another_setting_is_an_ordinary_one(name: str) -> None:
    hit = recognize(
        "terminal",
        {"command": f"petasos config set {name} 1"},
        protected=(),
        surface=hermes_surface(()),
        environ={},
    )
    assert hit is not None and hit.kind == "settings"


@pytest.mark.parametrize("role", ROLE_NAMES)
@pytest.mark.parametrize("level", LEVEL_NAMES)
def test_no_job_or_strictness_ends_a_protection(role: str, level: str) -> None:
    """Choosing one stays an ordinary setting because of this."""
    config = resolve({"enabled": True, "role": role, "level": level}).config
    assert config.fail_mode != "open"
    assert config.tools.enabled and config.tools.lineage.enabled and config.tools.fanout.enabled
    assert config.frequency.enabled and config.audit.enabled and config.egress.recognise_tools
    assert config.frequency.half_life_seconds >= 30
    assert config.sessions.ttl_seconds >= 600
    assert config.escalation.tier1 > 0 and config.escalation.tier3 <= 100
    assert config.tools.fanout.max_per_window <= 10
    assert config.rules.confidence_floor < 1.0
    for scanner in (config.scanners.prompt_guard, config.scanners.presidio):
        assert scanner.enabled != "off"
    assert config.scanners.prompt_guard.threshold < 1.0
    assert config.scanners.presidio.score_threshold < 1.0
