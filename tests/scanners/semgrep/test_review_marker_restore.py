"""Failed marker restoration leaves an empty root recoverable after a restart."""

import os
from pathlib import Path
from typing import Any

import pytest

from petasos.scanners.semgrep import roots


@pytest.mark.parametrize("failure", ["write", "replace"])
def test_failed_marker_restoration_does_not_leave_staging_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    pytest.importorskip("psutil")
    root = tmp_path / "psg-restore0"
    root.mkdir()
    (root / "petasos-owner.json").write_bytes(b"{}")
    original = os.rmdir

    def refuse_remove(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == root:
            raise PermissionError("root busy")
        original(path, *args, **kwargs)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise OSError("marker unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(os, "rmdir", refuse_remove)
        patch.setattr(os, failure, refuse)
        with pytest.raises(PermissionError, match="root busy"):
            roots.remove_owned_root(root)
    assert list(root.iterdir()) == []
    os.utime(root, (1, 1))
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    assert roots.recover_roots() == 1
    assert not root.exists()
