"""Prepare is an explicit registry step, independent of a host or scanner build."""

import os
import sys
from dataclasses import replace

import pytest

from petasos.cli import main
from petasos.scanners.prepare import PrepareContext, PrepareResult, prepare, terminal_attached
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
    assert main(["scanner", "prepare", "semgrep"]) == 0
    assert main(["scanner", "prepare", "unknown"]) == 2


def test_the_null_device_is_not_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    # Windows answers that this device is a terminal; nobody can type at it.
    with open(os.devnull) as null:
        monkeypatch.setattr(sys, "stdin", null)
        assert not terminal_attached()


def test_missing_or_closed_input_is_not_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", None)
    assert not terminal_attached()
    with open(os.devnull) as closed:
        pass
    monkeypatch.setattr(sys, "stdin", closed)
    assert not terminal_attached()
