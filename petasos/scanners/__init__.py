"""Expose scanner wrappers eagerly; load optional backend packages on first use."""

from __future__ import annotations

import logging

from petasos.scanners.minimal import MinimalScanner
from petasos.scanners.semgrep import SemgrepScanner

__all__: list[str] = ["MinimalScanner", "SemgrepScanner"]

_logger = logging.getLogger(__name__)


def _is_missing_package(exc: ImportError, expected_names: set[str]) -> bool:
    """Return True only if exc is a top-level 'module not found' for one of
    the expected package names."""
    exc_name = getattr(exc, "name", None)
    if exc_name is None:
        return False
    return exc_name in expected_names


try:
    from petasos.scanners.presidio import PresidioScanner, anonymize

    __all__ += ["PresidioScanner", "anonymize"]
except ImportError as _exc:
    if not _is_missing_package(_exc, {"presidio_analyzer", "presidio_anonymizer"}):
        raise
    _logger.debug("PresidioScanner not available: %s", _exc)
    del _exc

try:
    from petasos.scanners.prompt_guard import PromptGuardScanner  # noqa: F401

    __all__.append("PromptGuardScanner")
except ImportError as _exc:
    if not _is_missing_package(_exc, {"torch", "transformers"}):
        raise
    _logger.debug("PromptGuardScanner not available: %s", _exc)
    del _exc

_COMPOSE = (
    "Use petasos.scanners.registry.compose(config, BuildContext()): it returns the scanners "
    "and a status for each."
)
# What replaced the names this package exported in 0.5 and does not now.
_GONE = {
    "LlamaFirewallScanner": (
        "Use petasos.scanners.PromptGuardScanner for injected instructions. Its alignment "
        "check and CodeShield have no replacement."
    ),
    "LlmGuardScanner": (
        "Use petasos.scanners.PromptGuardScanner for injected instructions; the built-in "
        "scanner reports invisible characters. Its toxicity, topic and secret checks have no "
        "replacement."
    ),
    "ScannerBuildStatus": _COMPOSE,
    "ScannerOutcome": _COMPOSE,
    "build_scanners": _COMPOSE,
}


def __getattr__(name: str) -> object:
    # An import statement replaces the text of an AttributeError and keeps this one.
    if name in _GONE:
        raise ImportError(f"{__name__}.{name} was removed. {_GONE[name]}", name=__name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
