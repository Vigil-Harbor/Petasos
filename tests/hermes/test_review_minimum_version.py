"""The Hermes minimum is a final release, not a matching prerelease number."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from petasos.hermes.doctor_install import hermes_view

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "version,accepted",
    [
        ("0.23.1a1", False),
        ("0.23.1b2", False),
        ("0.23.1rc1", False),
        ("v0.23.1-rc.1", False),
        ("0.23.1.dev3", False),
        ("0.23.1rc1.dev2", False),
        ("0.23.2a1", True),
        ("0.23.2b2", True),
        ("0.23.2rc1", True),
        ("0.23.2.dev3", True),
        ("0.23.0", False),
        ("0.23.1", True),
        ("v0.23.1", True),
        ("0.24", True),
        ("0.23.1.post1", True),
        ("0.23.1+3.gabcdef.dirty", True),
        ("unknown", False),
        ("build 0.24.0", False),
        ("0.24.0-mystery", False),
        ("0.24.0rc1junk", False),
        ("0.24.0.1", False),
    ],
)
def test_hermes_minimum_requires_a_recognised_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, accepted: bool
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    manifest = SimpleNamespace(running_hermes_version=lambda: version)
    monkeypatch.setattr("petasos.hermes.host.load_module", lambda _: manifest)
    assert (hermes_view().status == "ok") is accepted
