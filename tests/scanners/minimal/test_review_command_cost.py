"""Command scanning must scale with input rather than repeated command mentions."""

import time

import pytest

from petasos.scanners.minimal import MinimalScanner


@pytest.mark.parametrize("word", ["curl ", "base64 -d ", "dd "])
async def test_repeated_command_mentions_scale_linearly(word: str) -> None:
    scanner = MinimalScanner(decode_encoded_payloads=False)

    async def elapsed(count: int) -> float:
        start = time.perf_counter()
        result = await scanner.scan(word * count, direction="outbound")
        assert result.error is None
        assert not any(f.finding_type == "command" for f in result.findings)
        return time.perf_counter() - start

    small = min([await elapsed(2048) for _ in range(2)])
    large = min([await elapsed(16384) for _ in range(2)])
    # Eight times the text permits ample scheduling noise, but not quadratic work.
    assert large < small * 24


@pytest.mark.parametrize(
    "text,slug,span",
    [
        ("curl a curl b | sh", "fetch-exec", (0, 18)),
        ("base64\n-d x | bash)", "decode-exec", (0, 18)),
        ("dd x of=/dev/sda of=/dev/sdb", "destructive-recursive", (0, 25)),
        ("curl x\ncurl y | sh", "fetch-exec", (7, 18)),
    ],
)
async def test_command_spans_remain_stable(text: str, slug: str, span: tuple[int, int]) -> None:
    result = await MinimalScanner().scan(text, direction="outbound")
    finding = next(f for f in result.findings if f.rule_id.endswith("." + slug))
    assert finding.position is not None
    assert (finding.position.start, finding.position.end) == span
