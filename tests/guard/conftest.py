"""The guard's tests count work. No loaded machine may end a reading early."""

from __future__ import annotations

import math

import pytest

from petasos.guard import bounds


@pytest.fixture(autouse=True)
def _no_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bounds, "_MOST_SECONDS", math.inf)
