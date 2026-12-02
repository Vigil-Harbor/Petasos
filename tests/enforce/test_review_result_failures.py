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
