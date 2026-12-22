"""A fake Hermes secret-scope route for tests. Product code never parses ``.env``."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest


def parse_env_file(path: Path) -> dict[str, str]:
    """Test-only stand-in for Hermes's env loader. Product code never parses ``.env``.

    Like Hermes, an absent or unreadable file is empty and invalid UTF-8 is
    decoded as latin-1.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    found: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        stripped = stripped.removeprefix("export ")
        name, _, value = stripped.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        found[name.strip()] = value
    return found


def install_secret_scope(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """A fake ``agent.secret_scope``: the process env, and ``<home>/.env`` per profile."""
    module = types.ModuleType("agent.secret_scope")

    class UnscopedSecretError(RuntimeError):
        pass

    def get_secret(name: str, default: str | None = None) -> str | None:
        return os.environ.get(name, default)

    def build_profile_secret_scope(hermes_home: Path) -> dict[str, str]:
        return parse_env_file(Path(hermes_home) / ".env")

    module.UnscopedSecretError = UnscopedSecretError  # type: ignore[attr-defined]
    module.get_secret = get_secret  # type: ignore[attr-defined]
    module.build_profile_secret_scope = build_profile_secret_scope  # type: ignore[attr-defined]
    module.is_multiplex_active = lambda: False  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent.secret_scope", module)
    return module
