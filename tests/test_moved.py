"""What code written against 0.5 meets when it imports or configures Petasos."""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import json
import re
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any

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


def test_a_look_for_a_removed_name_finds_nothing() -> None:
    for package, names in (("petasos", _GONE), ("petasos.session", _GONE)):
        module = importlib.import_module(package)
        for name in names:
            assert not hasattr(module, name)
            assert getattr(module, name, "none") == "none"
            with pytest.raises(AttributeError, match="was removed"):
                getattr(module, name)


def test_merge_findings_still_comes_from_the_pipeline_package() -> None:
    from petasos.pipeline.findings import merge_findings

    found: dict[str, object] = {}
    with pytest.warns(DeprecationWarning, match=r"from petasos\.pipeline\.findings"):
        exec("from petasos.pipeline import merge_findings", found)
    assert found["merge_findings"] is merge_findings


async def test_a_profile_argument_says_what_replaced_it() -> None:
    config = PetasosConfig()
    tracker = FrequencyTracker(config)
    pipeline: Any = petasos.Pipeline(config=config, frequency_tracker=tracker)
    old: Any = {"profile": "code_generation"}
    with pytest.raises(TypeError, match=r"Settings\(role=") as caught:
        petasos.Pipeline(**old)
    assert "Pipeline" in str(caught.value)
    with pytest.raises(TypeError, match="inspect.*roles are general, coding"):
        await pipeline.inspect("hello", **old)
    with pytest.raises(TypeError, match="ToolCallGuard.*no longer takes a profile"):
        ToolCallGuard(pipeline, tracker, config, **old)
    fourth: Any = (pipeline, tracker, config, None)
    with pytest.raises(TypeError, match="ToolCallGuard.*no longer takes a profile"):
        ToolCallGuard(*fourth)
    with pytest.raises(TypeError, match="unexpected keyword"):
        await pipeline.inspect("hello", colour="blue")
    assert (await pipeline.inspect("hello")).safe
    assert inspect.iscoroutinefunction(pipeline.inspect)
    assert "profile" not in inspect.signature(petasos.Pipeline).parameters


@pytest.mark.parametrize(
    ("kind", "name", "advice"),
    [
        ("pipeline", "activate", "Licensing was removed"),
        ("pipeline", "deactivate", "Licensing was removed"),
        ("pipeline", "default_profile", "replaced by roles"),
        ("pipeline", "list_profiles", "replaced by roles"),
        ("config", "copy", "cannot change"),
        ("config", "from_dict", "from_mapping"),
        ("config", "to_dict", "to_mapping"),
    ],
)
def test_a_removed_method_says_what_replaced_it(kind: str, name: str, advice: str) -> None:
    made: object = PetasosConfig() if kind == "config" else petasos.Pipeline()
    for owner in (made, type(made)):
        assert not hasattr(owner, name)
        with pytest.raises(AttributeError, match=f"{name} was removed.*{advice}"):
            getattr(owner, name)


_FOLLOWED = {
    "a 0.5 config document": (
        "petasos.PetasosConfig.from_dict({})",
        r"after (from \S+ import \S+)\.",
        r"""
data = {"tier1_threshold": 12.0}
exec(found)
config = eval(re.search(r"use (petasos\.resolve\(migrate.*?\.config)", text)[1])
assert config.escalation.tier1 == 12.0
data = petasos.config.to_mapping(config)
assert eval(re.search(r"Use (petasos\.config\.from_mapping\(.*?\)) for", text)[1]) == config
""",
    ),
    "a guard with the admin profile": (
        "ToolCallGuard(pipeline, tracker, petasos.PetasosConfig(), profile='admin')",
        r"use (petasos\.resolve\(\{.*\.config)",
        """
config = eval(found)
guard = ToolCallGuard(pipeline, tracker, config)
tiers = guard.config.escalation
assert (tiers.tier1, tiers.tier2, tiers.tier3) == (10.0, 20.0, 35.0)
petasos.resolve({"role": "research", "overrides": {"escalation": {
    "tier1": 25.0, "tier2": 45.0, "tier3": 70.0}}})
""",
    ),
    "a pipeline with a profile": (
        "petasos.Pipeline(profile='code_generation')",
        r"Pass (petasos\.resolve\(.*\)\.config) as config",
        r"""
for role in re.search(r"roles are (.*)\.$", text)[1].replace(" and ", ", ").split(", "):
    petasos.Pipeline(config=eval(found.replace("...", repr(role))))
""",
    ),
    "a stored session secret": (
        "petasos.PetasosConfig().session_secret",
        r"pass (petasos\.Secrets\(.*\)) as secrets",
        """
import base64
held = eval(found.replace("...", "'c2VjcmV0'"))
made = FrequencyTracker(petasos.PetasosConfig(), secrets=held)
assert made.mint_token("session", "host")
""",
    ),
    "a hash key": (
        "petasos.PetasosConfig().hash_key",
        r"pass (petasos\.Secrets\(.*\)) as secrets",
        """
hashed = {"overrides": {"anonymization": {"enabled": True, "mode": "hash"}}}
petasos.Pipeline(config=petasos.resolve(hashed).config, secrets=eval(found.replace("...", "'k'")))
""",
    ),
    "the Semgrep switch": (
        "petasos.PetasosConfig().semgrep_enabled",
        r"write (.*?\"off\")\.",
        """
config = petasos.PetasosConfig()
assert eval(found) is False
config = petasos.resolve({"overrides": {"scanners": {"semgrep": {"enabled": "on"}}}}).config
assert eval(found) is True
""",
    ),
    "the list of disabled scanners": (
        "petasos.PetasosConfig().disabled_scanners",
        r"when (.*?\"off\")\.",
        """
config = petasos.PetasosConfig()
assert eval(found) is False
config = petasos.resolve({"overrides": {"scanners": {"presidio": {"enabled": "off"}}}}).config
assert eval(found) is True
""",
    ),
}


@pytest.mark.parametrize("case", _FOLLOWED)
def test_what_the_error_prints_works_in_a_fresh_process(case: str) -> None:
    old, pattern, follow = _FOLLOWED[case]
    guard = """
from petasos.guard import ToolCallGuard
from petasos.session import FrequencyTracker
tracker = FrequencyTracker(petasos.PetasosConfig())
pipeline = petasos.Pipeline(frequency_tracker=tracker)
"""
    needs = guard if "Guard" in old or "Tracker" in follow else ""
    script = f"""import re, petasos
{needs}
try:
    {old}
except (AttributeError, TypeError) as exc:
    text = str(exc)
print(text)
found = re.search({pattern!r}, text)[1]
{follow}
print("followed")
"""
    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=Path(__file__).parents[1],
    )
    assert done.stdout.endswith("followed\n"), done.stdout + done.stderr


def test_a_session_secret_that_is_still_text_is_refused_at_once() -> None:
    text: Any = "c2VjcmV0"
    with pytest.raises(TypeError, match=r"base64\.b64decode") as caught:
        petasos.Secrets(session_secret=text)
    assert text not in str(caught.value)


def test_the_note_for_a_custom_profile_lists_roles_that_exist() -> None:
    (note,) = (n for n in migrate({"profile_name": "team"}).notes if "team" in n)
    for role in note.split("Roles are ")[1].split(". ")[0].split(", "):
        resolve(Settings(role=role))


def test_the_advice_for_the_config_methods_works_as_printed() -> None:
    import petasos.config

    config = resolve({"role": "coding", "overrides": {"escalation": {"tier1": 12.0}}}).config
    data = petasos.config.to_mapping(config)
    assert petasos.config.from_mapping(petasos.PetasosConfig, data) == config
    stored = {"tier1_threshold": 12.0}
    assert petasos.resolve(migrate(stored).settings).config.escalation.tier1 == 12.0


@pytest.mark.parametrize("move", MOVES, ids=[move.old for move in MOVES])
def test_reading_an_old_setting_says_where_it_is_now(move: FieldMove) -> None:
    config = PetasosConfig()
    if move.old in _CURRENT:
        getattr(config, move.old)
        return
    assert not hasattr(config, move.old)
    with pytest.raises(AttributeError) as caught:
        getattr(config, move.old)
    advice = str(caught.value).split(". ", 1)[1]
    if move.old == "semgrep_enabled":
        assert 'config.scanners.semgrep.enabled != "off"' in advice
    elif move.path in _CURRENT:
        assert advice == f"Since 0.6 read config.{move.path}."
    elif move.path in {"enabled", "role"}:
        assert advice.endswith(f"settings.{move.path}.")
        assert hasattr(resolve({}).settings, move.path)
    else:
        assert advice


def test_a_misspelt_setting_is_an_ordinary_missing_attribute() -> None:
    config = PetasosConfig()
    with pytest.raises(AttributeError, match="no setting 'tier_one'$"):
        config.tier_one  # type: ignore[attr-defined]  # noqa: B018
    assert dataclasses.replace(config, fail_mode="open").fail_mode == "open"


def test_migration_says_where_a_secret_goes_in_the_library_too() -> None:
    notes = " ".join(migrate({"hash_key": "k", "session_secret": "s"}).notes)
    for name in ("hash_key", "session_secret"):
        assert f"PETASOS_{name.upper()} in Hermes" in notes
        assert f"petasos.Secrets({name}=" in notes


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
