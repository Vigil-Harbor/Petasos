"""Speed-gate arithmetic, without scanning the public corpora."""

from __future__ import annotations

import pytest

from bench.speed_measure import ms_per_million


def test_ms_per_million_scales_to_one_million_characters() -> None:
    assert ms_per_million(250.0, 500_000) == 500.0
    assert ms_per_million(10.0, MILLION := 1_000_000) == 10.0
    del MILLION


def test_ms_per_million_rejects_an_empty_text() -> None:
    with pytest.raises(ValueError, match="positive"):
        ms_per_million(1.0, 0)
