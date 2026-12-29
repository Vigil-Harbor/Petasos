"""The committed plugin manifest is what the library would generate."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from packaging.requirements import Requirement

import petasos

if TYPE_CHECKING:
    import pytest

from petasos.hermes.manifest import render_manifest, render_plugin_project

_ROOT = Path(__file__).resolve().parents[2]

_PLUGIN = _ROOT / "hermes-plugin" / "petasos"


def test_committed_manifest_matches_the_generator() -> None:
    """Regenerating plugin.yaml produces the committed file."""
    committed = (_PLUGIN / "plugin.yaml").read_text(encoding="utf-8")
    assert committed == render_manifest()


def test_committed_project_matches_the_generator() -> None:
    """The directory version and the wheel range come from the package version."""
    committed = (_PLUGIN / "pyproject.toml").read_text(encoding="utf-8")
    assert committed == render_plugin_project()


def test_every_version_a_release_changes_agrees() -> None:
    """Hermes takes the plugin from git and the package from PyPI, so they must match."""
    manifest = yaml.safe_load((_PLUGIN / "plugin.yaml").read_text(encoding="utf-8"))
    project = tomllib.loads((_PLUGIN / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    tab = json.loads((_PLUGIN / "dashboard" / "manifest.json").read_text(encoding="utf-8"))
    found = {
        "plugin.yaml": manifest["version"],
        "pyproject.toml": project["version"],
        "dashboard/manifest.json": tab["version"],
    }
    fix = "Run: python -m scripts.write_plugin_version"
    assert found == dict.fromkeys(found, petasos.__version__), fix
    (dependency,) = project["dependencies"]
    wanted = Requirement(dependency)
    major, minor, *_ = petasos.__version__.split(".")
    assert wanted.name == "petasos"
    assert wanted.specifier.contains(petasos.__version__), fix
    # An earlier package may lack what the plugin imports. A later one must be
    # accepted, or two profiles of one Hermes could not move to it one by one.
    assert not wanted.specifier.contains(f"{major}.{int(minor) - 1}.99"), fix
    assert wanted.specifier.contains(f"{major}.{int(minor) + 1}.0"), fix


def test_generated_versions_and_wheel_range_follow_the_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(petasos, "__version__", "7.8.9")
    manifest = yaml.safe_load(render_manifest())
    project = tomllib.loads(render_plugin_project())["project"]
    assert manifest["version"] == project["version"] == "7.8.9"
    assert project["dependencies"] == ["petasos>=7.8.9"]


def test_manifest_declares_hermes_hf_token_as_an_optional_secret() -> None:
    """Regression for PET-326: hf_token is Hermes's own HF_TOKEN, in config_schema only."""
    manifest = yaml.safe_load(render_manifest())
    declared = manifest["config_schema"]["hf_token"]
    assert declared["type"] == "secret"
    assert declared["env"] == "HF_TOKEN"
    assert "Hermes's Hugging Face provider" in declared["description"]
    assert "requires_env" not in manifest
    assert "optional_env" not in manifest


def test_plugin_readme_discloses_and_quotes_no_attack() -> None:
    """Regression for PET-326: the rule 13 disclosures, and no text the scanner flags."""
    import asyncio

    from petasos.scanners.minimal import MinimalScanner

    text = (_PLUGIN / "README.md").read_text(encoding="utf-8")
    for heading in (
        "Network calls to third-party services",
        "Reads outside the plugin's own data",
        "Shell commands",
        "Long-running background processes",
        "Stored credentials",
    ):
        assert f"### {heading}" in text
    assert "\u2014" not in text
    scanner = MinimalScanner()
    for direction in ("inbound", "outbound"):
        result = asyncio.run(scanner.scan(text, direction=direction))
        assert result.findings == (), result.findings
