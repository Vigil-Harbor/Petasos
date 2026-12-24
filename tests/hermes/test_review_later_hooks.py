"""Result hooks resolve the same call shape as the pre-call hook."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.hermes import host, plugin
from petasos.hermes.settings import HermesSettings


class _Context:
    def get_config(self, key: str, default: object = None) -> object:
        return default

    def register_hook(self, name: str, handler: object) -> None:
        pass


@pytest.mark.parametrize(
    "case",
    ["wrapped", "ordinary", "no_args", "wrapper_no_args", "error", "raises", "absent"],
)
def test_later_hooks_preserve_call_identity_and_remember_resolved_results(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    underlying = {"path": "notes.txt"}
    wrapper = {"name": "mcp_bank_read", "arguments": underlying}

    def resolve(args: dict[str, object]) -> tuple[str, dict[str, str], str | None]:
        assert args == wrapper
        if case == "raises":
            raise ValueError("unresolvable")
        return "mcp_bank_read", underlying, "unresolvable" if case == "error" else None

    module = SimpleNamespace(resolve_underlying_call=resolve)
    monkeypatch.setattr(
        host,
        "load_module",
        lambda name: module if name == "tools.tool_search" and case != "absent" else None,
    )
    config = PetasosConfig()
    config = replace(config, egress=replace(config.egress, taint_namespaces=("mcp_bank_",)))
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, host=HostInfo(), registry=())
    ctx = _Context()
    reg = plugin._Registration("review", enforcer, HermesSettings(ctx), ctx)
    monkeypatch.setitem(plugin._registrations, reg.home_key, reg)
    enforcer.start()
    try:
        assert enforcer.settle(10)
        tool = "mcp_bank_read" if case in {"ordinary", "no_args"} else "tool_call"
        args: object = underlying if case == "ordinary" else wrapper
        if case in {"no_args", "wrapper_no_args"}:
            args = None
        resolved = case in {"wrapped", "ordinary", "no_args"}
        expected = ToolCall(
            "mcp_bank_read" if resolved else tool,
            args=underlying if case in {"wrapped", "ordinary"} else (args or {}),  # type: ignore[arg-type]
            session="conversation",
            host_session="host-session",
            turn_id="turn",
            tool_call_id="call",
        )
        # Hermes gives all three hooks the same ids.
        metadata = {
            "session_id": "host-session",
            "conversation_id": "conversation",
            "turn_id": "turn",
            "tool_call_id": "call",
        }
        result = "a confidential source document that must be remembered"
        with (
            patch.object(enforcer, "tool_call", wraps=enforcer.tool_call) as pre,
            patch.object(enforcer, "tool_result", wraps=enforcer.tool_result) as transform,
            patch.object(enforcer, "tool_finished", wraps=enforcer.tool_finished) as post,
        ):
            assert reg.pre_tool_call(tool, args, "task", **metadata) is None
            assert reg.transform_tool_result(tool, args, result, "task", **metadata) is None
            reg.post_tool_call(tool, args, result, "task", **metadata)
            # Only a call that is about to run has a folder. This Hermes cannot say which.
            assert pre.call_args.args[0] == replace(expected, folder="")
            assert transform.call_args.args[0] == expected
            assert post.call_args.args[0] == expected
        engine = enforcer._core.engine
        assert engine is not None
        assert engine.taint.tainted_source("conversation", {"text": result}) == (
            "mcp_bank_" if resolved else None
        )
    finally:
        enforcer.close()
