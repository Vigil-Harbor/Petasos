"""Names that ``petasos`` and ``petasos.session`` exported in 0.5 and do not now.

A name that only moved still works from its old package, with a
``DeprecationWarning`` that gives the import to use. Importing a name that is
gone raises ``ImportError`` and says what replaced it, and so does passing the
old ``profile`` argument, as a ``TypeError``.
"""

from __future__ import annotations

import functools
import importlib
import inspect
import sys
import warnings
from opcode import opmap
from types import MappingProxyType
from typing import TYPE_CHECKING, ParamSpec, TypeVar, cast

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FrameType

_P = ParamSpec("_P")
_R = TypeVar("_R")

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
        "petasos.pipeline": {"merge_findings": "petasos.pipeline.findings"},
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
LICENSE_ADVICE = "Licensing was removed in 0.6 and no feature needs a license, so delete the call."
PROFILE_ADVICE = (
    "Profiles were replaced by roles in 0.6. "
    "Pass petasos.resolve(petasos.Settings(role=...)).config as config. "
    "The roles are general, coding, research, support and admin."
)
# A guard took its thresholds from the profile, and a role has none of its own.
GUARD_PROFILE_ADVICE = (
    f"{PROFILE_ADVICE} The guard reads its own config argument, so pass it to the guard and "
    "to its pipeline. The old admin profile also stopped a conversation sooner, and research "
    "later. For the thresholds of admin, use petasos.resolve("
    '{"role": "admin", "overrides": {"escalation": '
    '{"tier1": 10.0, "tier2": 20.0, "tier3": 35.0}}}).config. '
    "Those of research were 25.0, 45.0 and 70.0."
)
_GONE = MappingProxyType(
    {
        "LicenseClaims": LICENSE_ADVICE,
        "LicenseState": LICENSE_ADVICE,
        "LicenseValidator": LICENSE_ADVICE,
        "ProfileResolver": PROFILE_ADVICE,
        "ResolvedProfile": PROFILE_ADVICE,
        "TierThresholds": (
            "Profiles no longer carry thresholds. "
            "Set escalation.tier1, escalation.tier2 and escalation.tier3 in the configuration."
        ),
        "validate_license": LICENSE_ADVICE,
    }
)


_IMPORT_FROM = opmap["IMPORT_FROM"]


def missing_name(package: str, name: str, advice: str | None, frame: FrameType) -> Exception:
    """The error for a name ``package`` does not have, looked up by ``frame``.

    ``from ... import name`` drops the text of an ``AttributeError``, so that
    statement gets an ``ImportError`` when there is advice to give. Any other
    lookup gets an ``AttributeError``, or ``hasattr`` and the default of
    ``getattr`` would fail.
    """
    if advice is None:
        return AttributeError(f"module {package!r} has no attribute {name!r}", name=name)
    text = f"{package}.{name} was removed. {advice}"
    if frame.f_code.co_code[frame.f_lasti] == _IMPORT_FROM:
        return ImportError(text, name=package)
    return AttributeError(text, name=name)


def without_profile(call: Callable[_P, _R]) -> Callable[_P, _R]:
    """Make a ``profile`` argument of ``call`` say what replaced it."""
    return _refusing_profile(call, PROFILE_ADVICE, None)


def without_guard_profile(call: Callable[_P, _R]) -> Callable[_P, _R]:
    """The same for the guard, which also took the profile as its fourth argument."""
    return _refusing_profile(call, GUARD_PROFILE_ADVICE, 5)


def _refusing_profile(call: Callable[_P, _R], advice: str, count: int | None) -> Callable[_P, _R]:
    """``count`` is how many positional arguments, ``self`` included, meant a profile."""

    def refuse(args: tuple[object, ...], kwargs: object) -> None:
        if "profile" in cast("dict[str, object]", kwargs) or len(args) == count:
            raise TypeError(f"{call.__qualname__}() no longer takes a profile. {advice}")

    if inspect.iscoroutinefunction(call):

        @functools.wraps(call)
        async def scan(*args: _P.args, **kwargs: _P.kwargs) -> object:
            refuse(args, kwargs)
            return await call(*args, **kwargs)

        return cast("Callable[_P, _R]", scan)

    @functools.wraps(call)
    def run(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        refuse(args, kwargs)
        return call(*args, **kwargs)

    return run


def old_name(package: str, name: str) -> object:
    """The object ``package`` exported as ``name`` in 0.5.

    Raises what :func:`missing_name` returns for a name that is gone. Call it
    from the package's own ``__getattr__``.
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
    raise missing_name(package, name, _GONE.get(name), sys._getframe(2))
