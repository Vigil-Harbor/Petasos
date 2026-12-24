"""Names that ``petasos`` and ``petasos.session`` exported in 0.5 and do not now.

A name that only moved still works from its old package, with a
``DeprecationWarning`` that gives the import to use. A name that is gone
raises ``ImportError`` and says what replaced it.
"""

from __future__ import annotations

import importlib
import warnings
from types import MappingProxyType

_MODEL = "petasos.model"
_COVERAGE = "petasos.coverage"
_GUARD = "petasos.guard"
_INGEST = "petasos.pipeline.ingest"
_MESSAGES = "petasos.enforce.messages"
_SEMGREP = "petasos.scanners.semgrep"
_SESSION = "petasos.session"

_FROM_SESSION = {
    "GuardResult": _GUARD,
    "IngestionScanResult": _INGEST,
    "ToolCallGuard": _GUARD,
    "format_block_message": _MESSAGES,
    "format_content_block": _MESSAGES,
    "format_pipeline_block_message": _MESSAGES,
    "format_result_notice": _MESSAGES,
    "scan_ingestion_result": _INGEST,
    "shorten_rule_id": _MESSAGES,
}
_MOVED = MappingProxyType(
    {
        _SESSION: _FROM_SESSION,
        "petasos": {
            **_FROM_SESSION,
            "Alert": _MODEL,
            "AlertManager": _SESSION,
            "AuditEmitter": _SESSION,
            "AuditEvent": _MODEL,
            "CoverageSpan": _COVERAGE,
            "FrequencyTracker": _SESSION,
            "FrequencyUpdateResult": _SESSION,
            "LineageRegistry": _SESSION,
            "NormalizedText": _MODEL,
            "RULE_TAXONOMY": "petasos.scanners.minimal",
            "ScanCoverage": _COVERAGE,
            "SemgrepCleanupError": _SEMGREP,
            "SemgrepCloseResult": _SEMGREP,
            "SemgrepLifecycleOwner": _SEMGREP,
            "SemgrepScanner": _SEMGREP,
            "SessionTaintStore": "petasos.session.taint",
            "SessionToken": _SESSION,
            "close_semgrep_runtime": _SEMGREP,
            "max_tier": _SESSION,
        },
    }
)

# What else to change, for a name whose old call no longer works as written.
_ALSO = MappingProxyType(
    {
        "ToolCallGuard": (
            "It no longer takes a profile: leave out the fourth argument, or profile=..., "
            "and give the pipeline and the guard the config of a role"
        ),
    }
)
_LICENSE = "Licensing was removed in 0.6 and no feature needs a license, so delete the call."
_PROFILE = (
    "Profiles were replaced by roles in 0.6. "
    "Use petasos.resolve(petasos.Settings(role=...)).config as the pipeline's config. "
    "The roles are general, coding, research, support and admin."
)
_GONE = MappingProxyType(
    {
        "LicenseClaims": _LICENSE,
        "LicenseState": _LICENSE,
        "LicenseValidator": _LICENSE,
        "ProfileResolver": _PROFILE,
        "ResolvedProfile": _PROFILE,
        "TierThresholds": (
            "Profiles no longer carry thresholds. "
            "Set escalation.tier1, escalation.tier2 and escalation.tier3 in the configuration."
        ),
        "validate_license": _LICENSE,
    }
)


def old_name(package: str, name: str) -> object:
    """The object ``package`` exported as ``name`` in 0.5.

    Raises ``ImportError`` for a removed name, because the import statement
    replaces the text of an ``AttributeError``. Any other name is an ordinary
    missing attribute.
    """
    module = _MOVED[package].get(name)
    if module is not None:
        also = _ALSO.get(name)
        warnings.warn(
            f"import {name} from {module}; importing it from {package} will stop working "
            f"in a later release{f'. {also}' if also else ''}",
            DeprecationWarning,
            stacklevel=3,
        )
        value: object = getattr(importlib.import_module(module), name)
        return value
    advice = _GONE.get(name)
    if advice is not None:
        raise ImportError(f"{package}.{name} was removed. {advice}", name=package)
    raise AttributeError(f"module {package!r} has no attribute {name!r}")
