"""Disk errors preserve destinations and reach people without a traceback."""

from __future__ import annotations

import errno
import json
import os
import stat
from contextlib import contextmanager
from typing import IO, TYPE_CHECKING, Any

import pytest

from petasos.hermes import host, install, pin_cmd, wheel
from petasos.hermes.commands import main
from petasos.hermes.file_write import atomic_write
from petasos.hermes.managed import Managed
from petasos.hermes.pinning import merge_pin, pin_values

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def _inject_disk_full(monkeypatch: pytest.MonkeyPatch, step: str) -> OSError:
    error = OSError(errno.ENOSPC, "No space left on device")

    def fail(*args: object, **kwargs: object) -> None:
        raise error

    if step in {"fsync", "replace"}:
        monkeypatch.setattr(os, step, fail)
    else:
        original_fdopen = os.fdopen

        @contextmanager
        def fdopen(fd: int, mode: str, **kwargs: Any) -> Iterator[IO[Any]]:
            with original_fdopen(fd, mode, **kwargs) as stream:
                if step == "write":
                    original_write = stream.write

                    def partial_write(data: Any) -> None:
                        original_write(data[:5])
                        raise error

                    monkeypatch.setattr(stream, "write", partial_write)
                else:
                    monkeypatch.setattr(stream, "flush", fail)
                yield stream

        monkeypatch.setattr(os, "fdopen", fdopen)
    return error


@pytest.mark.parametrize("writer", ["atomic", "pin"])
@pytest.mark.parametrize("step", ["write", "flush", "fsync", "replace"])
@pytest.mark.parametrize("existing", [False, True])
def test_failed_atomic_write_preserves_destination_and_removes_temporary(
    writer: str, step: str, existing: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "config.yaml"
    if existing:
        target.write_bytes(b"previous content\n")
        target.chmod(0o600)
    before = target.read_bytes() if existing else None
    mode = stat.S_IMODE(target.stat().st_mode) if existing else None
    error = _inject_disk_full(monkeypatch, step)
    with pytest.raises(OSError) as raised:
        if writer == "atomic":
            atomic_write(target, b"replacement content\n")
        else:
            pin_cmd.write_document(tmp_path, {"replacement": "content"})
    assert raised.value is error
    assert raised.value.errno == errno.ENOSPC
    assert (target.read_bytes() if target.exists() else None) == before
    if existing:
        assert stat.S_IMODE(target.stat().st_mode) == mode
    assert list(tmp_path.iterdir()) == ([target] if existing else [])


@pytest.mark.parametrize("caller", ["install_wheel", "install_files", "scanner", "pin", "unpin"])
def test_commands_report_disk_full_and_exit_nonzero(
    caller: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = tmp_path / "profile"
    home.mkdir()
    if caller.startswith("install"):
        source = tmp_path / wheel.wheel_filename()
        source.write_bytes(b"stand-in wheel")
        monkeypatch.setattr(wheel, "_existing_wheel", lambda: source)
        if caller == "install_files":
            saved = home / "plugins" / "petasos" / "wheels" / source.name
            saved.parent.mkdir(parents=True)
            saved.write_bytes(source.read_bytes())
            monkeypatch.setattr(install, "place_wheel", lambda directory: (saved, ""))
        argv = ["hermes", "install", "--force"]
    elif caller == "scanner":
        project = home / "plugins" / "petasos" / "pyproject.toml"
        project.parent.mkdir(parents=True)
        project.write_text('dependencies = ["petasos==0.5.0"]\n', encoding="utf-8")
        argv = ["scanner", "add", "presidio"]
    else:
        directory = tmp_path / "managed"
        directory.mkdir()
        profile = {"plugins": {"enabled": ["petasos"]}}
        document = merge_pin({"model": "unchanged"}, pin_values(profile, timeout=30.0))
        (directory / "config.yaml").write_text(json.dumps(document), encoding="utf-8")
        (home / "config.yaml").write_text(json.dumps(profile), encoding="utf-8")
        scope = Managed(directory, directory, document, document, frozenset(), True)
        monkeypatch.setattr(pin_cmd, "read_managed", lambda: scope)
        monkeypatch.setattr(pin_cmd, "effective_config", lambda: profile)
        monkeypatch.setattr(pin_cmd, "hook_timeout", lambda: 30.0)
        monkeypatch.setattr(pin_cmd, "pinned_settings", lambda: None)
        monkeypatch.setattr(host, "load_mapping", json.loads)
        argv = ["hermes", caller, "--write"]
        if caller == "unpin":
            argv.append("--accept-profile-changes")
    _inject_disk_full(monkeypatch, "fsync")
    code = main([*argv, "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 2
    assert "No space left on device" in captured.out + captured.err
    assert "Traceback" not in captured.out + captured.err


def test_a_failed_copy_of_a_built_wheel_leaves_no_build_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = tmp_path / "build"
    staging.mkdir()
    built = staging / wheel.wheel_filename()
    built.write_bytes(b"stand-in wheel")
    monkeypatch.setattr(wheel, "_existing_wheel", lambda: None)
    monkeypatch.setattr(wheel, "_source_root", lambda: tmp_path)
    monkeypatch.setattr(wheel, "_build", lambda root: (built, ""))
    error = _inject_disk_full(monkeypatch, "fsync")
    with pytest.raises(OSError) as raised:
        wheel.place_wheel(tmp_path / "wheels")
    assert raised.value is error
    assert not staging.exists()
