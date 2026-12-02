"""Explicit targets never silently fall back to another home."""

from pathlib import Path

import pytest

from petasos.hermes.install import install_plugin
from petasos.hermes.invocation import command, invocation, quote_path, released_command
from petasos.hermes.target import resolve_target
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.parametrize("blank", ["", "  ", "\t"])
@pytest.mark.parametrize("option", ["home", "profile"])
def test_blank_target_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blank: str, option: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "fallback"))
    with pytest.raises(ValueError, match=option):
        resolve_target(
            home=blank if option == "home" else str(tmp_path),
            profile=blank if option == "profile" else None,
        )


def test_released_install_advice_names_header_home(tmp_path: Path) -> None:
    home = tmp_path / "profiles" / "ops"
    result = install_plugin(
        home,
        home_reason="explicit",
        dry_run=True,
        force=False,
        released=True,
        run=False,
        color=False,
    )
    assert released_command(home) in result.text
    assert str(home) in released_command(home)


def test_unavailable_registered_command_scopes_both_install_routes(tmp_path: Path) -> None:
    with invocation(registered=True):
        advice = command("hermes install", home=tmp_path, registered_available=False)
    assert released_command(tmp_path) in advice
    assert str(tmp_path) in released_command(tmp_path)
    assert f"petasos hermes install --home {quote_path(tmp_path)}" in advice
