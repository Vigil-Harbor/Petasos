"""Prepare is an explicit registry step, independent of a host or scanner build."""

from dataclasses import replace

from petasos.cli import main
from petasos.scanners.prepare import PrepareContext, PrepareResult, prepare
from petasos.scanners.registry import REGISTRY


def test_no_prepare_is_ready() -> None:
    assert prepare(replace(REGISTRY[0], prepare=None), PrepareContext()).ready


def test_prepare_receives_terminal_capability_and_retry() -> None:
    def step(context: PrepareContext) -> PrepareResult:
        assert context.interactive is False
        return PrepareResult("needs_token", f"Set a token and run {context.retry_command}.")

    result = prepare(replace(REGISTRY[0], prepare=step), PrepareContext(retry_command="retry"))
    assert result.state == "needs_token"
    assert not result.ready
    assert "retry" in result.sentence


def test_library_prepare_does_not_require_a_hermes_home() -> None:
    assert main(["scanner", "prepare", "prompt_guard"]) == 0
    assert main(["scanner", "prepare", "unknown"]) == 2
