"""Result deadlines and internal failures keep the original content available."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.config import Secrets, Settings, resolve
from petasos.enforce import Enforcer, SettingsSnapshot, ToolCall
from tests.hermes.test_review_result_deadline import _SlowScanner

if TYPE_CHECKING:
    import pytest


def test_library_result_without_cap_keeps_configured_scan_budget() -> None:
    snapshot = SettingsSnapshot(True, resolve(Settings()).config, Secrets(), 1)
    enforcer = Enforcer(lambda: snapshot, registry=(), scanners=(_SlowScanner(),))
    try:
        enforcer.start()
        assert enforcer.settle(5)
        # This scanner needs longer than the short host deadlines in the adapter
        # tests; a library host supplies no cap and still gets a completed scan.
        assert enforcer.tool_result(ToolCall("read_file", session="s"), "ordinary text") is None
    finally:
        enforcer.close()


def test_unexpected_result_scan_failure_has_the_timeout_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = SettingsSnapshot(True, resolve(Settings()).config, Secrets(), 1)
    enforcer = Enforcer(lambda: snapshot, registry=())
    original = "original source text"
    call = ToolCall("read_file", session="s")
    try:
        enforcer.start()
        assert enforcer.settle(5)
        timed_out = enforcer.tool_result(call, original, timeout=0.0)
        assert timed_out is not None and "scanner unavailable" in timed_out

        def broken(core: object, timeout: float | None = None) -> float:
            raise RuntimeError("unexpected scan fault")

        monkeypatch.setattr("petasos.enforce.results._budget", broken)
        assert enforcer.tool_result(call, original) == timed_out
        assert timed_out.endswith("\n\n" + original)
    finally:
        enforcer.close()
