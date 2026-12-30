"""The siblings used when writing a file of stopped conversations."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

STOPS_NAME = "petasos-stops.jsonl"


def _target(path: str) -> str:
    """Where ``path`` leads. A name with no place of its own is left as it is written.

    Resolving such a name would put it in the working folder, and on Windows on a drive.
    The guard leaves out a protected name that is not absolute, and a sibling made from
    one must not come back as a path that is.
    """
    return os.path.realpath(path) if Path(path).is_absolute() else path


def stops_lock_path(path: str) -> str:
    """The lock shared by every spelling of one stop file's target."""
    return _target(path) + ".lock"


def stops_tmp_path(path: str) -> str:
    """The temporary file used to replace one stop file's target."""
    return _target(path) + ".tmp"


def protected_stops(paths: Iterable[str]) -> frozenset[str]:
    """Label stop files and their writer siblings, even when a link renamed the target."""
    return frozenset(
        sibling
        for path in paths
        if Path(path).is_absolute() and os.path.basename(path) == STOPS_NAME
        for sibling in (os.path.realpath(path), stops_lock_path(path), stops_tmp_path(path))
    )
