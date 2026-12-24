"""Doctor's look at a scanner's model: bounded in time, and one answer about it."""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

import pytest

from petasos.config.layers import resolve
from petasos.hermes import doctor_models
from petasos.hermes.dashboard.catalog import required_consequences
from petasos.hermes.doctor_advice import scanner_report
from petasos.hermes.invocation import advice_home
from petasos.scanners import prompt_guard as pg
from petasos.scanners.registry import REGISTRY, ScannerSpec

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_ALTERED = pg._altered_message(allow_model_download=False)
_MISSING = pg._prerequisite_message(allow_model_download=False)


def _registry(
    check: Callable[[], str | None], *, missing: bool = False
) -> tuple[ScannerSpec, ...]:
    class Stand:
        name = "prompt_guard"

        def availability(self) -> tuple[bool, str | None]:
            return (False, _MISSING) if missing else (True, None)

        def check_model(self) -> str | None:
            return check()

    return tuple(
        replace(spec, build=cast("Any", lambda *_: Stand()))
        for spec in REGISTRY
        if spec.id == "prompt_guard"
    )


def _line(registry: tuple[ScannerSpec, ...], **wait: float) -> Any:
    checks, suggestions, rows = scanner_report(resolve({}), registry=registry, **wait)
    check = next(c for c in checks if c.id == "scanner_prompt_guard")
    row = next(r for r in rows if r["id"] == "prompt_guard")
    return check, row, suggestions


def _going_on() -> doctor_models._Read | None:
    reads = [each for each in threading.enumerate() if isinstance(each, doctor_models._Read)]
    return next((each for each in reads if each.status.id == "prompt_guard"), None)


def test_a_model_that_takes_too_long_to_read_does_not_hold_up_the_report() -> None:
    release = threading.Event()
    reads: list[int] = []

    def slow() -> str:
        reads.append(1)
        release.wait(30)
        return _ALTERED

    registry = _registry(slow)
    try:
        began = time.monotonic()
        check, row, suggestions = _line(registry, model_wait=0.5)
        going_on = _going_on()
        assert going_on is not None
        assert 0.4 < time.monotonic() - began < 10
        assert check.status == "info" and "was not checked for damage" in check.summary
        assert "could not finish checking" in check.meaning and "present" in check.meaning
        assert row["state"] == "active" and not suggestions

        # The dashboard's settings route calls this on its event loop. The read
        # that is going on is neither repeated nor waited for again.
        required = resolve({"overrides": {"scanners": {"prompt_guard": {"enabled": "on"}}}})
        began = time.monotonic()
        assert required_consequences(required, registry=registry) == {}
        _line(registry, model_wait=0.5)
        assert time.monotonic() - began < 10 and len(reads) == 1
    finally:
        release.set()
    going_on.join(30)
    check, row, _ = _line(registry, model_wait=20)
    assert "damaged or was changed" in check.summary and row["state"] == "unavailable"


@pytest.mark.parametrize("missing", [False, True])
def test_an_installed_scanner_is_not_also_called_not_installed(missing: bool) -> None:
    check, _, suggestions = _line(_registry(lambda: _ALTERED, missing=missing), model_wait=20)
    assert "PromptGuard is installed but" in check.summary
    assert check.next_step.endswith("scanner add prompt_guard")
    assert not suggestions


def test_a_model_is_called_missing_only_after_the_look_at_it_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    monkeypatch.setattr(doctor_models, "_blocked", lambda _: release.wait(30) and None)
    try:
        check, row, _ = _line(_registry(lambda: None, missing=True), model_wait=0.1)
        going_on = _going_on()
    finally:
        release.set()
    assert check.status == "warn" and "could not finish checking why" in check.summary
    assert "missing" not in check.summary + check.meaning
    assert "scanner add" not in check.next_step and "doctor again" in check.next_step
    assert row["state"] == "unavailable" and going_on is not None
    going_on.join(30)
    check, _, _ = _line(_registry(lambda: None, missing=True), model_wait=20)
    assert "its model is missing" in check.summary and "scanner add" in check.next_step


def test_the_repair_names_the_home_doctor_was_asked_about(tmp_path: Path) -> None:
    """The look runs in a thread, and one process can serve two homes at once."""
    release = threading.Event()

    def slow() -> str:
        release.wait(30)
        return _ALTERED

    first, second = tmp_path / "first", tmp_path / "second"
    try:
        with advice_home(first):
            _line(_registry(slow), model_wait=0.1)
        with advice_home(second):
            check, row, _ = _line(_registry(lambda: _ALTERED), model_wait=20)
    finally:
        release.set()
    assert check.next_step == row["fix"] and check.next_step.endswith(str(second))
    assert "scanner add prompt_guard --home" in check.next_step


def test_reports_at_the_same_time_share_one_read(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    reads: list[int] = []

    def slow() -> None:
        reads.append(1)
        release.wait(30)

    looked = doctor_models._reading

    def look_slowly(status: Any) -> Any:
        found = looked(status)
        time.sleep(0.1)
        return found

    monkeypatch.setattr(doctor_models, "_reading", look_slowly)
    registry = _registry(slow)
    asking = [
        threading.Thread(target=_line, args=(registry,), kwargs={"model_wait": 0.5})
        for _ in range(4)
    ]
    try:
        for each in asking:
            each.start()
        for each in asking:
            each.join(30)
    finally:
        release.set()
    assert len(reads) == 1


def test_a_model_that_goes_missing_during_a_read_is_not_called_in_use() -> None:
    release = threading.Event()

    def slow() -> None:
        release.wait(30)

    try:
        check, _, _ = _line(_registry(slow), model_wait=0.1)
        assert "is in use" in check.summary
        check, row, _ = _line(_registry(slow, missing=True), model_wait=20)
    finally:
        release.set()
    assert "its model is missing" in check.summary and row["state"] == "unavailable"


def _snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hub home"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    from pathlib import Path as _Path

    folder = _Path(pg._snapshot_dir())
    folder.mkdir(parents=True)
    for file in pg.MODEL_FILES:
        (folder / file.name).write_bytes(b"x")
    return folder / "model.safetensors"


def test_a_model_file_without_read_permission_is_not_called_damaged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _snapshot(tmp_path, monkeypatch)

    def guarded(path: str, mode: str) -> Any:
        if path == str(refused):
            raise PermissionError(13, "Permission denied", path)
        return open(path, mode)

    monkeypatch.setattr(doctor_models, "open", guarded, raising=False)
    check, row, suggestions = _line(_registry(lambda: _ALTERED), model_wait=20)
    assert check.status == "warn" and "cannot be read" in check.summary
    assert "damaged or was changed" not in check.summary and str(refused) in check.meaning
    assert "permission to read" in check.next_step and "scanner add" not in check.next_step
    assert row["fix"] == check.next_step and not suggestions


@pytest.mark.skipif(
    os.name != "posix" or getattr(os, "geteuid", lambda: 0)() == 0,
    reason="needs file permissions that bind this account",
)
@pytest.mark.parametrize("what", ["file", "folder"])
def test_the_command_given_for_an_unreadable_model_restores_access(
    what: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _snapshot(tmp_path, monkeypatch)
    # A hub snapshot holds links to the blobs beside it.
    blob = refused.parents[2] / "blobs" / "abc"
    blob.parent.mkdir()
    refused.rename(blob)
    refused.symlink_to(blob)
    (blob if what == "file" else refused.parent).chmod(0)

    def check() -> str | None:
        return None if os.access(refused, os.R_OK) else _ALTERED

    line, _, _ = _line(_registry(check), model_wait=20)
    assert "cannot be read" in line.summary and line.next_step.startswith("chmod ")
    subprocess.run(shlex.split(line.next_step), check=True)
    assert _line(_registry(check), model_wait=20)[0].status == "ok"
