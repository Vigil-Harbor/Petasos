"""Stand-ins that several enforcement tests use."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine


def run_now(work: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
    """Run work that waits for nothing, also inside a test that has a loop."""
    try:
        work().send(None)
    except StopIteration as done:
        return done.value
    raise AssertionError("the work waited for something")
