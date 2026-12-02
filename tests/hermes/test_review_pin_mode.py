"""Managed policy stays readable to its existing audience."""

import os
from pathlib import Path

import pytest

from petasos.hermes.pin_cmd import write_document
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.skipif(os.name == "nt", reason="POSIX file permissions")
@pytest.mark.parametrize("mode", [None, 0o644, 0o640])
def test_direct_pin_preserves_mode(tmp_path: Path, mode: int | None) -> None:
    target = tmp_path / "config.yaml"
    if mode is not None:
        target.write_text("{}")
        target.chmod(mode)
    write_document(tmp_path, {"model": "keep"})
    assert target.stat().st_mode & 0o777 == (mode if mode is not None else 0o644)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file permissions")
def test_prepared_pin_preserves_existing_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "config.yaml"
    target.write_text("{}")
    target.chmod(0o640)
    monkeypatch.setattr("petasos.hermes.pin_cmd.writable", lambda path: False)
    advice = write_document(tmp_path, {"model": "keep"})
    assert "install -m 0640 -- " in advice
