"""Repair advice preserves home paths as a single literal shell argument."""

import shlex
from pathlib import Path

import pytest

from petasos.hermes.config_set import set_one
from petasos.hermes.doctor_support import enable_command, install_command
from petasos.hermes.install import install_plugin
from petasos.hermes.invocation import command
from petasos.hermes.scanners_cmd import change_scanner
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.parametrize(
    "suffix", ["Hermes's", "two words' home", "home;echo", "home$(echo)", "home&next"]
)
def test_advice_round_trips_shell_characters(tmp_path: Path, suffix: str) -> None:
    home = tmp_path / suffix
    text, code = set_one(home, "enabled", "true")
    assert code == 2
    config = text.split("Next: ")[1].strip()
    text, code = change_scanner(home, "presidio", present=True)
    assert code == 2
    scanner = text.split("Next: ")[1].strip()
    for advice in (config, scanner, install_command(home)):
        lexer = shlex.shlex(advice, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        assert list(lexer)[-2:] == ["--home", str(home)]
    assert shlex.split(enable_command(home))[0] == f"HERMES_HOME={home}"
    assert shlex.split(command("hermes install", home=home))[-2:] == ["--home", str(home)]
    target = home / "plugins" / "petasos"
    target.mkdir(parents=True)
    (target / "plugin.yaml").write_text("name: other\n")
    result = install_plugin(
        home,
        home_reason="explicit",
        dry_run=False,
        force=False,
        released=False,
        run=False,
        color=False,
    )
    assert result.exit_code == 2
    repair = next(
        line.removeprefix("Next: ")
        for line in result.text.splitlines()
        if line.startswith("Next: ")
    )
    lexer = shlex.shlex(repair, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    assert list(lexer)[-3:] == ["--home", str(home), "--force"]


def test_posix_system_advice_quotes_for_its_shell_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from petasos.hermes import invocation
    from petasos.hermes.invocation import quote_path

    home = tmp_path / "Hermes's"
    monkeypatch.setattr(invocation, "os", SimpleNamespace(name="nt"))
    assert shlex.split("install -- " + quote_path(home, shell="posix"))[-1] == str(home)
