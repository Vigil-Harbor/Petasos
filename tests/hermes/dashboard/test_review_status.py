"""Protection summaries agree with the doctor's installation checks."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

from petasos.hermes.dashboard.scope import load_home
from petasos.hermes.dashboard.status import operating, record_signing, status
from petasos.hermes.doctor_model import Check
from petasos.hermes.manifest import render_manifest
from petasos.scanners.registry import REGISTRY, BuildContext, ScannerSpec

if TYPE_CHECKING:
    from pathlib import Path


def _home(path: Path) -> Path:
    (path / "config.yaml").write_text(
        "plugins:\n  enabled: [petasos]\n  entries:\n"
        "    petasos:\n      settings:\n        role: support\n"
    )
    plugin = path / "plugins" / "petasos"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text("from petasos.hermes.plugin import register\n")
    (plugin / "plugin.yaml").write_text(render_manifest())
    return plugin


@pytest.mark.parametrize(
    "damaged",
    [
        "missing_directory",
        "missing_python",
        "foreign_python",
        "missing_manifest",
        "foreign_manifest",
    ],
)
def test_invalid_plugin_files_cannot_report_protection_on(tmp_path: Path, damaged: str) -> None:
    plugin = _home(tmp_path)
    if damaged == "missing_directory":
        for path in plugin.iterdir():
            path.unlink()
        plugin.rmdir()
    elif damaged == "missing_python":
        (plugin / "__init__.py").unlink()
    elif damaged == "foreign_python":
        (plugin / "__init__.py").write_text("x = 1\n")
    elif damaged == "missing_manifest":
        (plugin / "plugin.yaml").unlink()
    else:
        (plugin / "plugin.yaml").write_text("name: other\n")
    body = status(load_home(tmp_path), registry=())
    assert body["doctor"]["verdict"] == "not_protected"
    assert body["protection"] == "off"
    assert all(row["operating"]["code"] != "running" for row in body["scanners"])
    assert body["choices_note"]


def test_unavailable_check_stays_failed_when_protection_is_paused() -> None:
    assert operating({"state": "unavailable"}, loaded=True, paused=True) == {
        "code": "failed",
        "label": "Failed",
    }
    assert operating({"state": "active"}, loaded=True, paused=True)["code"] == "paused"


def test_signing_setup_preserves_the_history_of_earlier_keys() -> None:
    body = record_signing(
        {}, "profile", session_check=Check(id="session_secret", status="warn", summary="invalid")
    )
    steps = " ".join(body["steps"])
    assert "earlier key" in steps
    assert "unsigned records stay unsigned" in steps.lower()


def _absent_registry() -> tuple[ScannerSpec, ...]:
    def absent(_section: Any, _context: BuildContext) -> Any:
        raise ImportError("Optional backend is not installed")

    return tuple(replace(spec, build=absent) for spec in REGISTRY)


def test_recommendations_come_from_the_real_doctor_suggestions(tmp_path: Path) -> None:
    _home(tmp_path)
    body = status(load_home(tmp_path), registry=_absent_registry())
    assert body["recommendations"] == body["doctor"]["suggestions"]
    rows = {row["id"]: row for row in body["coverage"]["missing"]}
    assert rows["prompt_guard"]["recommended"] is True
    assert rows["presidio"]["recommended"] is True
    assert rows["semgrep"]["recommended"] is False
