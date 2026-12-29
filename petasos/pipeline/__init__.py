"""Content scanning orchestration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.moved import old_name
from petasos.pipeline.pipeline import Pipeline

__all__ = ["Pipeline"]

if not TYPE_CHECKING:
    # Hidden from type checkers, which should report the old import.
    def __getattr__(name: str) -> object:
        return old_name(__name__, name)
