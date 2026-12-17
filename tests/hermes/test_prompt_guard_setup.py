"""Host policy, failure mode, doctor/Checks agreement and the real prepare child."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import pytest

from petasos.config.layers import resolve
from petasos.hermes.doctor_advice import scanner_report
from petasos.hermes.scanner_setup import host_registry, prepare_in_runtime
from petasos.pipeline import Pipeline
from petasos.scanners import prompt_guard as pg
from petasos.scanners.model_check import fault_of
from petasos.scanners.registry import REGISTRY, BuildContext, compose, spec_for


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    pg._reset_for_tests()
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("HF_TOKEN_PATH", str(tmp_path / "hf" / "token"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(pg, "_REQUIRED_PACKAGES", ())
    monkeypatch.setenv("HF_TOKEN", "hf_synthetic_no_download")
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    yield
    pg._reset_for_tests()


@pytest.mark.parametrize(
    ("mode", "safe"), [("open", True), ("degraded", False), ("closed", False)]
)
async def test_missing_model_never_downloads_and_fail_mode_applies(
    monkeypatch: pytest.MonkeyPatch, mode: Literal["open", "degraded", "closed"], safe: bool
) -> None:
    # anyio created its event loop before the block (also required on Windows).
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("scan used network"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("scan used DNS"))
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("scan spawned"))
    monkeypatch.setattr(pg, "_load", lambda **kwargs: pytest.fail("missing model was loaded"))
    resolved = resolve({"overrides": {"scanners": {"presidio": {"enabled": "off"}}}})
    config = replace(resolved.config, fail_mode=mode)
    composition = compose(config, BuildContext(), registry=host_registry(REGISTRY))
    status = next(s for s in composition.statuses if s.id == "prompt_guard")
    assert status.state == "unavailable" and not status.missing
    scanner = next(s for s in composition.scanners if s.name == "prompt_guard")
    assert isinstance(scanner, pg.PromptGuardScanner)
    assert "scanner add prompt_guard" in (scanner.availability()[1] or "")
    result = await Pipeline(composition.scanners, config=config).inspect("A plain sentence")
    assert result.safe is safe
    assert any(r.scanner_name == "prompt_guard" and r.error for r in result.scanner_results)
    checks, _, rows = scanner_report(resolved)
    check = next(c for c in checks if c.id == "scanner_prompt_guard")
    row = next(r for r in rows if r["id"] == "prompt_guard")
    assert check.status == "warn" and row["state"] == status.state
    assert "model is missing" in check.summary
    assert "scanner add prompt_guard" in check.next_step
    assert "scanner add prompt_guard" in str(row["fix"])


async def test_cache_disappearing_between_probe_and_load_cannot_enable_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pg, "_snapshot_complete", lambda: True)
    scanner = next(
        s
        for s in compose(
            resolve({}).config, BuildContext(), registry=host_registry(REGISTRY)
        ).scanners
        if s.name == "prompt_guard"
    )
    loaded: list[bool] = []

    def load(*, local_files_only: bool) -> tuple[Any, Any]:
        loaded.append(local_files_only)
        raise OSError("snapshot disappeared")

    monkeypatch.setattr(pg, "_load", load)
    result = await scanner.scan("plain text")
    assert result.error
    # The load check finds the snapshot gone before anything is loaded; no
    # load, and so no download, is attempted.
    assert loaded == []
    fault = fault_of(result)
    assert fault is not None and fault.cause == "missing"


def test_library_default_still_allows_download() -> None:
    composition = compose(resolve({}).config, BuildContext())
    assert next(s for s in composition.statuses if s.id == "prompt_guard").state == "active"


def test_real_prepare_child_no_token_no_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.hermes.environment import Runtime

    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(Path(sys.executable))
    )
    # The child is given the null device as its input, whatever this run has:
    # Windows calls that device a terminal, and a prompt there would never return.
    run: Any = subprocess.run

    def run_without_input(*args: Any, **kwargs: Any) -> Any:
        return run(*args, stdin=subprocess.DEVNULL, **kwargs)

    monkeypatch.setattr(subprocess, "run", run_without_input)
    spec = spec_for("prompt_guard")
    assert spec is not None
    env = dict(os.environ, HF_TOKEN="", HUGGING_FACE_HUB_TOKEN="")
    result = prepare_in_runtime(tmp_path, spec, env=env)
    # Base installations return not_installed; the extras lane must reach needs_token.
    if os.environ.get("PETASOS_REQUIRE_PROMPT_GUARD") == "1":
        assert result.state == "needs_token"
    else:
        assert result.state in {"needs_token", "not_installed"}
    assert "scanner add prompt_guard" in result.sentence
