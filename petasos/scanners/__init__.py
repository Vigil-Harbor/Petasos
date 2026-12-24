"""Expose scanner wrappers eagerly; load optional backend packages on first use."""

from __future__ import annotations

import logging
import sys
from opcode import opmap
from typing import TYPE_CHECKING

from petasos.scanners.minimal import MinimalScanner
from petasos.scanners.semgrep import SemgrepScanner

if TYPE_CHECKING:
    from types import FrameType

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

_PROMPT_GUARD = (
    "Use PromptGuardScanner from petasos.scanners for injected instructions. It needs "
    "petasos[prompt-guard] and a model that Meta gives access to; petasos scanner prepare "
    "prompt_guard downloads it and says what it needs."
)
_IMPORT_FROM = opmap["IMPORT_FROM"]
# What replaced the names this package exported in 0.5 and does not now.
_GONE = {
    "LlamaFirewallScanner": (
        f"{_PROMPT_GUARD} LlamaFirewall's alignment check and CodeShield have no replacement."
    ),
    "LlmGuardScanner": (
        f"{_PROMPT_GUARD} The built-in scanner reports invisible characters. LLM Guard's "
        "toxicity, topic and secret checks have no replacement."
    ),
    "ScannerBuildStatus": (
        "Use ScannerStatus from petasos.scanners.registry. Its scanner_id is now id, "
        "display_name is label and outcome is state."
    ),
    "ScannerOutcome": (
        "Use ScannerState from petasos.scanners.registry. Its values are active, "
        "not_installed, off and unavailable."
    ),
    "build_scanners": (
        "Use compose and BuildContext from petasos.scanners.registry: "
        "compose(config, BuildContext()). It returns one object, not a pair: read its "
        "scanners, and its statuses for the optional ones. The Semgrep arguments now go to "
        "BuildContext."
    ),
}


def _from_import(frame: FrameType) -> bool:
    """Whether ``frame`` is at the name of a ``from ... import name`` statement."""
    return frame.f_code.co_code[frame.f_lasti] == _IMPORT_FROM


# Hidden from type checkers, which would otherwise accept any name from here.
if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        text = f"module {__name__!r} has no attribute {name!r}"
        if name in _GONE:
            text = f"{__name__}.{name} was removed. {_GONE[name]}"
            # The import statement drops the text of an AttributeError. Any other
            # lookup must raise one, or hasattr and getattr's default would fail.
            if _from_import(sys._getframe(1)):
                raise ImportError(text, name=__name__)
        raise AttributeError(text, name=name)
