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
