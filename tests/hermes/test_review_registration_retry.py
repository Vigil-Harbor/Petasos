"""A failed host attachment cannot poison a later plugin registration."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.hermes import plugin
from tests.hermes.test_plugin import _Ctx, _Manager

if TYPE_CHECKING:
    from pathlib import Path


def test_failed_registration_is_removed_and_retry_starts_enforcer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    manager = _Manager(tmp_path)

    class _Reject(_Ctx):
        def register_hook(self, name: str, handler: object) -> None:
            if name == "pre_approval_request":
                raise RuntimeError("host rejected hook")
            super().register_hook(name, handler)

    try:
        with pytest.raises(RuntimeError, match="host rejected hook"):
            plugin.register(_Reject(manager=manager))
        assert str(tmp_path.resolve()) not in plugin._registrations
        # Hermes disposes a failed load's hooks, then creates a fresh context.
        manager._hooks.clear()
        ctx = _Ctx(manager=manager)
        plugin.register(ctx)
        enforcer = plugin._registrations[str(tmp_path.resolve())].enforcer
        assert enforcer.settle(5)
        assert enforcer.status().state == "ready"
        assert enforcer._core._started
        assert set(manager._hooks) == set(plugin.HOOKS)
    finally:
        plugin.close()
