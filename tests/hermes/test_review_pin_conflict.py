"""A prepared pin cannot silently replace a newer managed document."""

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from petasos.hermes.pin_cmd import change_pin
from petasos.hermes.pinning import merge_pin
from tests.hermes.test_pin import scope as scope
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.skipif(os.name == "nt", reason="POSIX administrator command preview")
@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("changed", [False, True])
def test_staged_pin_refuses_changed_target(
    scope: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    existing: bool,
    changed: bool,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(scope.home))
    monkeypatch.setattr("petasos.hermes.pin_cmd.writable", lambda directory: False)
    target = scope.directory / "config.yaml"
    if existing:
        target.write_text(json.dumps({"model": "before"}))
    text, code = change_pin(scope.home, write=True)
    assert code == 0
    # These are ordinary commands in a directory owned by the test, without elevation.
    script = text.split("Run these system commands with administrator rights:\n")[1].split(
        "Then run "
    )[0]
    if changed:
        target.write_text(json.dumps({"model": "new", "approvals": "keep"}))
    before = target.read_bytes() if target.exists() else None
    result = subprocess.run(["sh", "-c", script], capture_output=True, text=True, check=False)
    if changed:
        assert result.returncode != 0
        assert "changed" in result.stderr.lower()
        assert target.read_bytes() == before
    else:
        assert result.returncode == 0, result.stderr
        assert json.loads(target.read_text())["plugins"]["enabled"] == ["petasos", "other"]


def test_direct_pin_refuses_edit_after_snapshot(
    scope: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(scope.home))
    target = scope.directory / "config.yaml"
    target.write_text(json.dumps({"model": "before"}))

    def concurrent_edit(existing: Mapping[str, Any], values: Mapping[str, Any]) -> dict[str, Any]:
        proposed = merge_pin(existing, values)
        target.write_text(json.dumps({"model": "new", "approvals": "keep"}))
        return proposed

    monkeypatch.setattr("petasos.hermes.pin_cmd.merge_pin", concurrent_edit)
    text, code = change_pin(scope.home, write=True)
    assert code == 2 and "changed" in text.lower()
    assert json.loads(target.read_text()) == {"model": "new", "approvals": "keep"}
