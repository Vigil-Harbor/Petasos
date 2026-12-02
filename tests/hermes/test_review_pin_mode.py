"""Managed policy stays readable to its existing audience."""

import os
from pathlib import Path

import pytest

from petasos.hermes.pin_cmd import write_document


@pytest.mark.skipif(os.name == "nt", reason="POSIX file permissions")
@pytest.mark.parametrize("mode", [None, 0o644, 0o640])
def test_direct_pin_preserves_mode(tmp_path: Path, mode: int | None) -> None:
    target = tmp_path / "config.yaml"
    if mode is not None:
        target.write_text("{}")
        target.chmod(mode)
    write_document(tmp_path, {"model": "keep"})
    assert target.stat().st_mode & 0o777 == (mode if mode is not None else 0o644)
