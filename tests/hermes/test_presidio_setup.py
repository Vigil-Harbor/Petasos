"""The doctor and Checks rows agree with the scanner's no-download availability."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.config.layers import resolve
from petasos.hermes.doctor_advice import scanner_report
from petasos.hermes.scanner_setup import host_registry
from petasos.scanners import presidio, presidio_model
from petasos.scanners.registry import REGISTRY, BuildContext, compose

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("prepared", [False, True])
async def test_doctor_and_checks_agree_with_real_scanner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prepared: bool
) -> None:
    monkeypatch.setattr(presidio, "_REQUIRED_PACKAGES", ())
    monkeypatch.setattr(presidio_model, "prepared_model", lambda: tmp_path if prepared else None)
    resolved = resolve({})
    checks, _, rows = scanner_report(resolved)
    check = next(c for c in checks if c.id == "scanner_presidio")
    row = next(r for r in rows if r["id"] == "presidio")
    composition = compose(resolved.config, BuildContext(), registry=host_registry(REGISTRY))
    scanner = next(s for s in composition.scanners if s.name == "presidio")
    assert isinstance(scanner, presidio.PresidioScanner)
    assert scanner.availability()[0] is prepared
    assert row["state"] == ("active" if prepared else "unavailable")
    assert check.status == ("ok" if prepared else "warn")
    if not prepared:
        assert "scanner add presidio" in check.next_step
        assert "scanner add presidio" in str(row["fix"])
        assert (await scanner.scan("ordinary text")).error == presidio_model.MODEL_MISSING


def test_library_default_retains_presidio_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(presidio, "_REQUIRED_PACKAGES", ())
    monkeypatch.setattr(presidio_model, "prepared_model", lambda: None)
    composition = compose(resolve({}).config, BuildContext())
    assert next(s for s in composition.statuses if s.id == "presidio").state == "active"
