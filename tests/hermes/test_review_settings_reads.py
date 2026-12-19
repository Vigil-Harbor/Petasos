"""Unusable files and absent settings on temporary profiles."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from petasos.cli import main
from petasos.config import Settings, resolve
from petasos.hermes.settings import HermesSettings, profile_binding
from tests.hermes.conftest import write_plugin
from tests.hermes.test_settings import _Store

if TYPE_CHECKING:
    from pathlib import Path


def test_undecodable_profile_is_broken(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_bytes(b"# invalid UTF-8: \xe9\n")
    assert profile_binding(path) == ("broken", None)


def test_config_set_reports_undecodable_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_plugin(tmp_path)
    path = tmp_path / "config.yaml"
    content = b"plugins:\n  enabled: [petasos]\n# \xe9\n"
    path.write_bytes(content)
    assert main(["config", "set", "level", "strict", "--home", str(tmp_path)]) == 2
    output = capsys.readouterr()
    assert "settings file could not be read" in output.out
    assert "Traceback" not in output.out + output.err
    assert path.read_bytes() == content


def test_bound_profile_secrets_come_from_hermes_route(tmp_path: Path, secret_scope: Any) -> None:
    """Regression for PET-326: a named profile's secrets are what Hermes's builder returns."""
    seen: list[Path] = []

    def build(hermes_home: Path) -> dict[str, str]:
        seen.append(hermes_home)
        return {"PETASOS_HASH_KEY": "k"}

    secret_scope.build_profile_secret_scope = build
    source = HermesSettings(_Store())
    source.bind_profile(tmp_path)
    snapshot = source()
    assert snapshot.secrets.hash_key == "k"
    assert seen == [tmp_path]


@pytest.mark.parametrize("body", [None, "", "model:\n  default: example\n"])
def test_fresh_bound_profile_without_settings_uses_defaults(
    tmp_path: Path, body: str | None
) -> None:
    if body is not None:
        (tmp_path / "config.yaml").write_text(body, encoding="utf-8")
    source = HermesSettings(_Store())
    source.bind_profile(tmp_path)
    snapshot = source()
    assert snapshot.error is None
    assert snapshot.armed
    assert snapshot.config == resolve(Settings()).config


@pytest.mark.parametrize("body", ["- not a mapping\n", "petasos:\n  enabled: true\n"])
def test_bound_malformed_and_legacy_profiles_stay_unusable(tmp_path: Path, body: str) -> None:
    (tmp_path / "config.yaml").write_text(body, encoding="utf-8")
    source = HermesSettings(_Store())
    source.bind_profile(tmp_path)
    assert source().error is not None
