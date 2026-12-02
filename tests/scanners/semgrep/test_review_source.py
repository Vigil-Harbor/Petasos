"""Bounded projection preserves omitted offsets and strict JSON number syntax."""

from petasos.scanners.semgrep.engine import result_for
from petasos.scanners.semgrep.source import select_sources
from tests.scanners.semgrep.helpers import require


async def test_upstream_truncation_keeps_the_earlier_source_budget_gap() -> None:
    text = "```python\n" + "eval(a)\n" * 1000 + "```\n\n```python\nexec(b)\n```\n"
    clipped = await select_sources(text, max_bytes=4096)
    paged = await select_sources(text, max_bytes=4096, total=len(text) + 1000)
    assert clipped.tail is not None
    coverage = require(result_for(paged, completed={0}).coverage)
    assert any(
        span.start == clipped.tail and span.end == len(text) + 1000 for span in coverage.spans
    )


async def test_non_ascii_digits_use_the_malformed_json_fallback() -> None:
    for number in ("1٢", "1.٢", "1e٢"):
        selected = await select_sources(f'[{number}, "eval(x)"]')
        assert selected.targets
        assert all(target.region.projection == "raw" for target in selected.targets)
    for number in ("12", "1.2", "1e2", "-1.2e-3"):
        selected = await select_sources(f'[{number}, "eval(x)"]')
        assert selected.targets
        assert all(target.region.projection == "json_string" for target in selected.targets)
