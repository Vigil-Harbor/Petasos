"""Host-neutral, explicit scanner setup; never called by inspection."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from petasos.scanners.registry import ScannerSpec


@dataclass(frozen=True, slots=True)
class PrepareContext:
    """Setup's terminal capability and the command to retry after a failure.

    Terminal input may be used only when ``interactive`` is true. Credentials
    for future steps belong in the process environment, never in this record.
    ``notify`` receives a sentence before a step that can take minutes.
    """

    interactive: bool = False
    retry_command: str = "petasos scanner prepare"
    notify: Callable[[str], None] | None = None

    def say(self, sentence: str) -> None:
        """Announce a long step before it starts; silent when nobody listens."""
        if self.notify is not None:
            self.notify(sentence)


@dataclass(frozen=True, slots=True)
class PrepareResult:
    """A stable machine state and one actionable sentence; ready means complete."""

    state: str
    sentence: str

    @property
    def ready(self) -> bool:
        """Whether setup completed."""
        return self.state == "ready"


def terminal_attached() -> bool:
    """Whether standard input is a terminal a person can type at.

    Windows reports its null device as a terminal, and a prompt there reads
    the console whatever standard input is, so a console is confirmed first.
    A process with no terminal must be told what is needed, never left waiting.
    """
    stream = sys.stdin
    try:
        if stream is None or not stream.isatty():
            return False
        if sys.platform != "win32":
            return True
        import ctypes
        import msvcrt

        mode = ctypes.c_ulong()
        handle = msvcrt.get_osfhandle(stream.fileno())
        return bool(
            ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode))
        )
    except (AttributeError, OSError, ValueError):
        return False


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


__all__ = ["PrepareContext", "PrepareResult", "prepare", "terminal_attached"]
