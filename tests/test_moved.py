"""What code written against 0.5 meets when it imports or configures Petasos."""

from __future__ import annotations

import importlib
import json
import re
import warnings

import pytest

import petasos
from petasos.config import ConfigError, PetasosConfig, Settings, leaves, resolve, to_mapping
from petasos.config.migrate import migrate
from petasos.config.moves import MOVES, PROFILE_TO_ROLE, FieldMove
from petasos.guard import ToolCallGuard
from petasos.session import FrequencyTracker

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


def test_normalize_imported_the_old_way_still_normalizes() -> None:
    from petasos import normalize as old
    from petasos.normalize import normalize

    text = "p\u0430yp4l"
    with pytest.warns(DeprecationWarning, match=r"import normalize from petasos\.normalize"):
        found = old(text, fold_leet=False)  # type: ignore[operator]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert found == normalize(text, fold_leet=False)


def test_the_guard_warning_covers_its_changed_call() -> None:
    with pytest.warns(DeprecationWarning) as caught:
        exec("from petasos import ToolCallGuard", {})
    assert "leave out the fourth argument" in str(caught[0].message)
    config = PetasosConfig()
    tracker = FrequencyTracker(config)
    pipeline = petasos.Pipeline(config=config, frequency_tracker=tracker)
    ToolCallGuard(pipeline, tracker, config)


def test_an_unknown_name_is_an_ordinary_missing_name() -> None:
    assert not hasattr(petasos, "NoSuchName")
    with pytest.raises(ImportError, match="cannot import name"):
        exec("from petasos import NoSuchName", {})


def _advice(old: str, where: str) -> str:
    """What someone is told who still uses the 0.5 setting ``old``."""
    with pytest.raises(ConfigError) as caught:
        if where == "config":
            PetasosConfig(**{old: None})  # type: ignore[arg-type]
        else:
            resolve({old: None} if where == "document" else {"overrides": {old: None}})
    ((path, message),) = caught.value.errors
    assert path == (f"overrides.{old}" if where == "overrides" else old)
    assert "Did you mean" not in message
    return message.split(". ", 1)[1]


def _follow(advice: str, value: object, where: str) -> PetasosConfig:
    """The configuration that results from doing exactly what ``advice`` prints."""
    written = advice[advice.index("{") : advice.rindex("}") + 1]
    document = json.loads(written.replace("...", json.dumps(value)))
    if "petasos.resolve(" in advice or where != "config":
        return resolve(document).config
    return PetasosConfig(**document)


def _value_at(config: PetasosConfig, path: str) -> object:
    value: object = to_mapping(config)
    for part in path.split("."):
        assert isinstance(value, dict)
        value = value[part]
    return value


_CURRENT = {info.path for info in leaves(PetasosConfig)}
# ``enabled`` is still a name in a settings document, and two names did not change.
_PLACES = [
    (move, where)
    for move in MOVES
    for where in ("config", "document", "overrides")
    if not (move.old == "enabled" and where == "document")
    and not (move.old in _CURRENT and where != "document")
]


@pytest.mark.parametrize(
    ("move", "where"), _PLACES, ids=[f"{move.old}-{where}" for move, where in _PLACES]
)
def test_the_advice_for_every_old_setting_works_as_printed(move: FieldMove, where: str) -> None:
    advice = _advice(move.old, where)
    if move.kind == "leaf":
        assert move.path is not None
        value = _value_at(PetasosConfig(), move.path)
        assert _value_at(_follow(advice, value, where), move.path) == value
    elif move.old == "enabled":
        written = advice[advice.index("{") : advice.rindex("}") + 1].replace("...", "false")
        assert resolve(json.loads(written)).settings.enabled is False
    elif move.old == "profile_name":
        renamed = dict(re.findall(r'"(\w+)" for (\w+)', advice))
        roles = {old: new for new, old in renamed.items()}
        for profile, role in PROFILE_TO_ROLE.items():
            followed = _follow(advice.split(", with")[0], roles.get(profile, profile), where)
            assert followed == resolve({"role": role}).config
    elif move.old == "semgrep_enabled":
        for old, new in {True: "on", False: "off"}.items():
            assert f'"{new}" for {str(old).lower()}' in advice
            converted = resolve(migrate({"semgrep_enabled": old}).settings).config
            followed = _follow(advice, new, where)
            assert followed.scanners.semgrep.enabled == new
            assert converted.scanners.semgrep.enabled == new
    elif move.old == "disabled_scanners":
        for scanner in ("prompt_guard", "presidio", "semgrep"):
            assert scanner in advice
            followed = _follow(advice.replace("<id>", scanner), None, where)
            assert getattr(followed.scanners, scanner).enabled == "off"
            converted = resolve(migrate({"disabled_scanners": [scanner]}).settings).config
            assert getattr(converted.scanners, scanner).enabled == "off"
        assert "llm_guard and llama_firewall were removed" in advice
    elif move.old in {"hash_key", "session_secret"}:
        assert f"PETASOS_{move.old.upper()}" in advice
        value = "key" if move.old == "hash_key" else b"secret"
        held = petasos.Secrets(**{move.old: value})  # type: ignore[arg-type]
        petasos.Pipeline(host_id="host", secrets=held)
    elif move.old == "host_id":
        petasos.Pipeline(host_id="host")
        assert "host_id=... to petasos.Pipeline" in advice
    else:
        assert advice.endswith("Delete it.")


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
