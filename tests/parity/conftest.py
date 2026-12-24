"""Keep the recorded verdicts independent of the shell."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_exported_hermes_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replay without ``HERMES_HOME``.

    A relative name such as ``config.yaml`` is tried against the Hermes home
    when one is exported, so two corpus cases gain a self-change finding that
    the record, made without it, does not have.
    """
    monkeypatch.delenv("HERMES_HOME", raising=False)
