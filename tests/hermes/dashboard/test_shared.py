"""Draft copying uses the same JavaScript as the shipped dashboard."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("removed", [[], ["another"]])
def test_replacing_a_draft_setting_replaces_its_pending_removals(removed: list[str]) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the dashboard JavaScript")
    shared = Path(__file__).resolve().parents[3] / "hermes-plugin/dashboard-src/05-shared.js"
    script = (
        shared.read_text()
        + """
const draft = {
  overrides: {tools: {aliases: {}}, rules: {severity_overrides: {}}},
  remove: {"tools.aliases": ["shell2"], "rules.severity_overrides": ["rule"]}
};
const candidate = {overrides: {tools: {aliases: {other: "terminal"}}}};
const names = JSON.parse(process.argv[1]);
if (names.length) candidate.remove = {"tools.aliases": names};
const before = JSON.stringify(draft);
const copied = mergeDraft(draft, candidate, {"tools.aliases": true});
console.log(JSON.stringify({copied, unchanged: before === JSON.stringify(draft)}));
"""
    )
    result = subprocess.run(
        [node, "-e", script, json.dumps(removed)],
        check=True,
        capture_output=True,
        text=True,
    )
    answer = json.loads(result.stdout)
    assert answer["copied"]["remove"].get("tools.aliases", []) == removed
    assert answer["copied"]["remove"]["rules.severity_overrides"] == ["rule"]
    assert answer["copied"]["overrides"]["tools"]["aliases"] == {"other": "terminal"}
    assert answer["unchanged"] is True
