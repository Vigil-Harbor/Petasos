"""The siblings used when writing a file of stopped conversations."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

STOPS_NAME = "petasos-stops.jsonl"


def stops_lock_path(path: str) -> str:
    """The lock shared by every spelling of one stop file's target."""
    return os.path.realpath(path) + ".lock"


def stops_tmp_path(path: str) -> str:
    """The temporary file used to replace one stop file's target."""
    return os.path.realpath(path) + ".tmp"


def protected_stops(paths: Iterable[str]) -> frozenset[str]:
    """Label stop files and their writer siblings, even when a link renamed the target."""
    return frozenset(
        sibling
        for path in paths
        if os.path.isabs(path) and os.path.basename(path) == STOPS_NAME
        for sibling in (os.path.realpath(path), stops_lock_path(path), stops_tmp_path(path))
    )
