"""What code written against 0.5 meets when it imports or configures Petasos."""

from __future__ import annotations

import importlib
import warnings

import pytest

import petasos
from petasos.config import ConfigError, PetasosConfig, Settings, leaves, resolve
from petasos.config.migrate import migrate
from petasos.config.moves import MOVES

# ``petasos.__all__`` and ``petasos.session.__all__`` in the 0.5.0 release.
_ROOT_0_5_TEXT = """
Alert AlertManager AuditEmitter AuditEvent CoverageSpan Direction ScanCoverage FrequencyTracker
FrequencyUpdateResult GuardResult format_block_message format_content_block
format_pipeline_block_message format_result_notice IngestionScanResult LicenseClaims LicenseState
LicenseValidator LineageRegistry max_tier MinimalScanner NormalizedText PetasosConfig Pipeline
PipelineResult Position ProfileResolver RULE_TAXONOMY ResolvedProfile SessionToken ScanFinding
ScanResult Scanner SessionTaintStore Severity SemgrepScanner SemgrepLifecycleOwner
SemgrepCloseResult SemgrepCleanupError close_semgrep_runtime TierThresholds ToolCallGuard normalize
scan_ingestion_result shorten_rule_id validate_license
"""
_SESSION_0_5_TEXT = """
Alert AlertManager AuditEmitter AuditEvent EscalationResult FrequencyTracker derive_tier
FrequencyUpdateResult GuardResult LineageRegistry max_tier format_block_message
format_content_block format_pipeline_block_message format_result_notice IngestionScanResult
LicenseClaims LicenseState LicenseValidator ProfileResolver ResolvedProfile SessionToken
TIER3_FLOOR TierThresholds ToolCallGuard evaluate_escalation evaluate_tier scan_ingestion_result
shorten_rule_id validate_license
"""
_GONE = {
    "LicenseClaims",
    "LicenseState",
    "LicenseValidator",
    "ProfileResolver",
    "ResolvedProfile",
    "TierThresholds",
    "validate_license",
}
_OLD_EXPORTS = [("petasos", name) for name in _ROOT_0_5_TEXT.split() if name != "normalize"] + [
    ("petasos.session", name) for name in _SESSION_0_5_TEXT.split()
]


@pytest.mark.parametrize(("package", "name"), _OLD_EXPORTS)
def test_every_0_5_export_still_works_or_says_what_replaced_it(package: str, name: str) -> None:
    module = importlib.import_module(package)
    statement = f"from {package} import {name}"
    if name in _GONE:
        with pytest.raises(ImportError, match="was removed") as caught:
            exec(statement, {})
        assert "0.6" in str(caught.value) or "escalation.tier1" in str(caught.value)
        return
    found: dict[str, object] = {}
    if name in module.__all__:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            exec(statement, found)
        return
    with pytest.warns(DeprecationWarning, match=f"import {name} from petasos") as caught_warnings:
        exec(statement, found)
    # The import the warning gives is the same object, and does not warn.
    advised = str(caught_warnings[0].message).split(";")[0].split(" from ")[1]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert getattr(importlib.import_module(advised), name) is found[name]


def test_the_function_normalize_is_in_the_module_of_that_name() -> None:
    from petasos.normalize import normalize

    assert normalize("p\u0430ypal").normalized == "paypal"


def test_an_unknown_name_is_an_ordinary_missing_name() -> None:
    assert not hasattr(petasos, "NoSuchName")
    with pytest.raises(ImportError, match="cannot import name"):
        exec("from petasos import NoSuchName", {})


@pytest.mark.parametrize("old", [move.old for move in MOVES if move.old != "host_id"])
def test_every_0_5_setting_name_is_explained(old: str) -> None:
    current = {info.path for info in leaves(PetasosConfig)}
    if old in current:
        return
    with pytest.raises(ConfigError) as caught:
        PetasosConfig(**{old: None})  # type: ignore[arg-type]
    ((path, message),) = caught.value.errors
    assert path == old
    assert "Did you mean" not in message
    advice = message.split(". ", 1)[1]
    if advice.startswith("Since 0.6 it is"):
        assert advice.split('"')[1] in current
    if old != "enabled":
        with pytest.raises(ConfigError) as beside:
            resolve({old: None})
        assert advice in beside.value.errors[0][1]


def test_the_advice_for_profiles_names_the_roles_there_are() -> None:
    with pytest.raises(ImportError) as caught:
        exec("from petasos import ProfileResolver", {})
    listed = str(caught.value).split("The roles are ")[1].rstrip(".")
    for role in listed.replace(" and ", ", ").split(", "):
        resolve(Settings(role=role))


def test_a_whole_0_5_configuration_converts() -> None:
    old = {"tier1_threshold": 12.0, "session_ttl_seconds": 60.0, "profile_name": "code_generation"}
    resolved = resolve(migrate(old).settings)
    assert resolved.settings.role == "coding"
    assert resolved.config.escalation.tier1 == 12.0
    assert resolved.config.sessions.ttl_seconds == 60.0
