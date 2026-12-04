"""Pasted doctor advice retains a home selected before Petasos parsed arguments."""

from __future__ import annotations

import argparse
import json
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from petasos.hermes.commands import install_registered_cli, main, run_registered
from petasos.hermes.home import hermes_root
from petasos.hermes.invocation import command, quote_path
from tests.hermes.conftest import healthy_home, write_config
from tests.hermes.test_review_install_support import isolated_home as isolated_home

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize(
    "active,selected,override,named",
    [
        (None, "default", False, False),
        ("ops", "ops", False, False),
        (None, "ops", False, True),
        ("dev", "ops", False, True),
        ("ops", "default", False, True),
        (None, "ops", True, True),
    ],
)
def test_doctor_advice_compares_with_fresh_shell_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    registered: bool,
    active: str | None,
    selected: str,
    override: bool,
    named: bool,
) -> None:
    root = hermes_root()
    root.mkdir(parents=True)
    if active:
        (root / "profiles" / active).mkdir(parents=True)
        (root / "active_profile").write_text(active, encoding="utf-8")
    home = root if selected == "default" else root / "profiles" / selected
    healthy_home(home, monkeypatch)
    write_config(
        home,
        json.dumps(
            {
                "plugins": {
                    "enabled": ["petasos"],
                    "entries": {
                        "petasos": {
                            "settings": {
                                "overrides": {"scanners": {"prompt_guard": {"enabled": "off"}}}
                            }
                        }
                    },
                }
            }
        ),
    )
    monkeypatch.setenv("HERMES_HOME", str(root if override else home))
    if override:
        monkeypatch.delenv("HERMES_HOME")
        monkeypatch.setitem(
            sys.modules,
            "hermes_constants",
            SimpleNamespace(get_hermes_home_override=lambda: str(home)),
        )
    args = ["doctor", "--json"]
    parser = argparse.ArgumentParser()
    install_registered_cli(parser)
    code = run_registered(parser.parse_args(args)) if registered else main(args)
    report = json.loads(capsys.readouterr().out)
    assert report["home"] == str(home)
    assert code == report["exit_code"]
    expected = command(
        "config set scanners.prompt_guard.enabled auto",
        registered=registered,
        home=home if named else False,
    )
    assert any(expected in suggestion for suggestion in report["suggestions"])
    if not named:
        assert all("--home" not in suggestion for suggestion in report["suggestions"])
    assert command("doctor") == "petasos doctor"


def test_unresolvable_fresh_shell_default_keeps_the_home_named(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A default that cannot be resolved does not prove a plain command reaches this home."""
    root = hermes_root()
    home = healthy_home(root / "profiles" / "ops", monkeypatch)
    (root / "active_profile").write_text("missing", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    main(["doctor", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["home"] == str(home)
    assert report["suggestions"]
    assert all(
        f"--home {quote_path(home)}" in suggestion
        for suggestion in report["suggestions"]
        if "petasos " in suggestion
    )


@pytest.mark.parametrize("active", [None, "ops"])
def test_plain_doctor_without_environment_keeps_plain_advice(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    active: str | None,
) -> None:
    root = hermes_root()
    home = healthy_home(root if active is None else root / "profiles" / active, monkeypatch)
    if active:
        (root / "active_profile").write_text(active, encoding="utf-8")
    monkeypatch.delenv("HERMES_HOME")
    main(["doctor", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["home"] == str(home)
    assert all("--home" not in suggestion for suggestion in report["suggestions"])
