"""Host-neutral, explicit scanner setup; never called by inspection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from petasos.scanners.registry import ScannerSpec


@dataclass(frozen=True, slots=True)
class PrepareContext:
    """Setup's terminal capability and the command to retry after a failure.

    Terminal input may be used only when ``interactive`` is true. Credentials
    for future steps belong in the process environment, never in this record.
    """

    interactive: bool = False
    retry_command: str = "petasos scanner prepare"


@dataclass(frozen=True, slots=True)
class PrepareResult:
    """A stable machine state and one actionable sentence; ready means complete."""

    state: str
    sentence: str

    @property
    def ready(self) -> bool:
        """Whether setup completed."""
        return self.state == "ready"


def prepare(spec: ScannerSpec, context: PrepareContext) -> PrepareResult:
    """Run the registry's optional setup step without involving a host."""
    if spec.prepare is None:
        return PrepareResult("ready", f"{spec.label} needs no additional preparation.")
    try:
        return spec.prepare(context)
    except KeyboardInterrupt:
        return PrepareResult(
            "interrupted",
            f"{spec.label} setup was interrupted; run {context.retry_command} again.",
        )
    except Exception:
        # A backend may handle credentials: do not echo an arbitrary exception.
        return PrepareResult(
            "failed", f"{spec.label} setup did not finish; run {context.retry_command} again."
        )


__all__ = ["PrepareContext", "PrepareResult", "prepare"]
