"""Repair advice preserves home paths as a single literal shell argument."""

import os
import re
import shlex
from pathlib import Path

import pytest

from petasos.hermes.config_set import set_one
from petasos.hermes.doctor_support import enable_command, install_command
from petasos.hermes.install import install_plugin
from petasos.hermes.invocation import command
from petasos.hermes.scanners_cmd import change_scanner
from tests.hermes.test_review_install_support import isolated_home as isolated_home


def _words(advice: str) -> list[str]:
    """The words of ``advice`` as the shell it was written for reads them."""
    if os.name == "nt":
        # PowerShell: a single-quoted word is literal, and '' inside it is one quote.
        words: list[str] = []
        for quoted, plain in re.findall(r"'((?:[^']|'')*)'|(\S+)", advice):
            words.append(quoted.replace("''", "'") if quoted or not plain else plain)
        return words
    lexer = shlex.shlex(advice, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return list(lexer)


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
        assert _words(advice)[-2:] == ["--home", str(home)]
    if os.name == "nt":
        # There the home is named in words after the command, not in a shell assignment.
        assert str(home) in enable_command(home)
    else:
        assert shlex.split(enable_command(home))[0] == f"HERMES_HOME={home}"
    assert _words(command("hermes install", home=home))[-2:] == ["--home", str(home)]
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
    assert _words(repair)[-3:] == ["--home", str(home), "--force"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("C:\\Users\\me\\AppData\\Local\\hermes", "C:\\Users\\me\\AppData\\Local\\hermes"),
        ("C:\\Users\\me\\My Hermes", "'C:\\Users\\me\\My Hermes'"),
        ("C:\\Users\\O'Neil\\hermes", "'C:\\Users\\O''Neil\\hermes'"),
        ("C:\\x\\a;b", "'C:\\x\\a;b'"),
        ("C:\\x\\a&b", "'C:\\x\\a&b'"),
        ("C:\\x\\$(y)", "'C:\\x\\$(y)'"),
    ],
)
def test_powershell_quoting_leaves_plain_paths_alone(text: str, expected: str) -> None:
    from petasos.hermes.invocation import quote_path

    assert quote_path(text, shell="powershell") == expected


def test_posix_system_advice_quotes_for_its_shell_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from petasos.hermes import invocation
    from petasos.hermes.invocation import quote_path

    home = tmp_path / "Hermes's"
    monkeypatch.setattr(invocation, "os", SimpleNamespace(name="nt"))
    assert shlex.split("install -- " + quote_path(home, shell="posix"))[-1] == str(home)


@pytest.mark.parametrize(
    ("python", "expected"),
    [
        ("C:\\Python314\\python.exe", "C:\\Python314\\python.exe -m petasos doctor"),
        (
            "C:\\Program Files\\Python\\python.exe",
            "& 'C:\\Program Files\\Python\\python.exe' -m petasos doctor",
        ),
    ],
)
def test_windows_python_fallback_uses_the_call_operator_only_when_quoted(
    monkeypatch: pytest.MonkeyPatch, python: str, expected: str
) -> None:
    from types import SimpleNamespace

    from petasos.hermes import invocation

    monkeypatch.setattr(invocation, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr("sys.executable", python)
    assert command("doctor", registered=True, registered_available=False) == expected
