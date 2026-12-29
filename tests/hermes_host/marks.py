"""Skip the Hermes host tests unless a sandbox was prepared."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

requires_hermes_sandbox = pytest.mark.skipif(
    not os.environ.get("PETASOS_HERMES_SANDBOX"),
    reason="PETASOS_HERMES_SANDBOX is not set to a prepared Hermes sandbox",
)


def _sandbox_version() -> tuple[int, int, int] | None:
    """The Hermes release the sandbox was prepared at, from its manifest."""
    root = os.environ.get("PETASOS_HERMES_SANDBOX")
    if not root:
        return None
    try:
        tag = json.loads((Path(root) / "sandbox-manifest.json").read_text(encoding="utf-8"))["tag"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", str(tag))
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def hermes_at_least(version: tuple[int, int, int]) -> bool:
    """Whether the sandbox runs ``version`` or later. An unreadable tag counts as newer."""
    found = _sandbox_version()
    return found is None or found >= version


def compacts_in_place() -> bool:
    """Whether the sandbox's Hermes keeps a session through a compaction whatever the setting.

    From v1.1.2 ``compression.in_place: false`` only warns. v1.1.1 still makes a new session.
    A sandbox whose tag cannot be read is not known to, so its tests must see a new session.
    """
    found = _sandbox_version()
    return found is not None and found >= (1, 1, 2)


def requires_hermes_at_least(version: tuple[int, int, int]) -> pytest.MarkDecorator:
    """Skip when the sandbox runs an older Hermes; an unreadable tag still runs."""
    return pytest.mark.skipif(
        not hermes_at_least(version),
        reason=f"needs Hermes v{'.'.join(map(str, version))} behaviour; sandbox has v"
        + ".".join(map(str, _sandbox_version() or ())),
    )
