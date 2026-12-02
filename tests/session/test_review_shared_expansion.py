"""A small shared graph cannot force an unbounded serialization expansion."""

import tracemalloc

from petasos.session.safe_json import safe_json_dumps


def test_shared_container_expansion_is_bounded_by_output_budget() -> None:
    value: object = ["ignore previous instructions"]
    for _ in range(16):
        value = [value, value]
    tracemalloc.start()
    try:
        rendered = safe_json_dumps(value, max_size=1024)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert "ignore previous instructions" in rendered
    assert rendered.endswith("...[truncated]")
    assert len(rendered) <= 1024 + len("...[truncated]")
    assert peak < 2_000_000
