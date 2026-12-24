"""One conversation beside another plugin that asks about every command.

Run through the sandbox wrapper. The turn is Hermes's own, with the scripted
model of ``helper_harness``; the other plugin loads before Petasos. A command
that reaches execution stops at the tripwire of ``order_harness``.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__" and __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.hermes_host import order_harness
from tests.hermes_host.helper_harness import _server
from tests.hermes_host.petasos_harness import _import, _merge_config, _reset
from tests.hermes_host.sandbox_guard import hermes_home, sandbox_root

_CHANGE = "hermes plugins disable petasos"
# Hermes flags the second half itself, after the plugins have had their say.
_FLAGGED = f"{_CHANGE}; chmod 777 config"
_OTHER = '''"""A fixture that asks about every command while a file is there."""
from pathlib import Path
def pre(tool_name="", args=None, **kwargs):
    if tool_name == "terminal" and Path(__file__).with_name("asks").exists():
        return {"action": "approve", "message": "the other plugin asks", "rule_key": "other"}
def register(ctx):
    ctx.register_hook("pre_tool_call", pre)
'''
# The command, whether the other plugin asks too, and what the person answers it.
_STEPS = {
    "alone": (_CHANGE, False, ""),
    "both": (_CHANGE, True, "once"),
    "for_the_session": (r"\chmod 644 config", True, "session"),
    "after_that": (_CHANGE, True, ""),
    "hermes_too": (_FLAGGED, True, ""),
}


class _Turn:
    def __init__(self, asks: Path) -> None:
        self.asks = asks
        self.left = list(_STEPS)
        self.now = ""
        self.other = ""
        self.seen: dict[str, dict[str, Any]] = {}

    def person(self, command: str, description: str, **_kwargs: Any) -> str:
        order_harness.PROMPTS.append({"description": description[:60]})
        if not command.startswith("<"):
            return "deny"  # Hermes's own later question; the plugins have had theirs.
        return self.other if description.startswith("the other plugin") else "once"

    def answer(self, messages: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
        if self.now:
            results = [m.get("content") for m in messages if m.get("role") == "tool"]
            self.seen[self.now] = {
                "ran": _STEPS[self.now][0] in order_harness.EXECUTED,
                "asked": [prompt["description"] for prompt in order_harness.PROMPTS],
                "result": str(results[-1])[:400],
            }
        self.now = self.left.pop(0) if self.left else ""
        if not self.now:
            return None
        order_harness.EXECUTED.clear()
        order_harness.PROMPTS.clear()
        command, asks, self.other = _STEPS[self.now]
        self.asks.touch() if asks else self.asks.unlink(missing_ok=True)
        return "terminal", {"command": command}


def run() -> dict[str, Any]:
    other = hermes_home() / "plugins" / "a-asks"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text(_OTHER, encoding="utf-8")
    (other / "plugin.yaml").write_text(
        "name: a-asks\nversion: '1'\ndescription: x\nprovides_hooks:\n  - pre_tool_call\n",
        encoding="utf-8",
    )
    turn = _Turn(other / "asks")
    server = _server(turn)
    base = f"http://127.0.0.1:{server.server_port}/v1"
    model = {"provider": "custom", "default": "scripted", "base_url": base}
    _merge_config(
        {
            "model": {**model, "context_length": 200000},
            "plugins": {"enabled": ["petasos", "a-asks"]},
        }
    )
    _reset({"tools": {"dangerous_posture": "approve"}})
    manager = _import("hermes_cli.plugins").get_plugin_manager()
    manager.discover_and_load()
    from petasos.hermes import plugin

    (registration,) = plugin._registrations.values()
    assert registration.enforcer.settle(30)
    order_harness._install("manual")
    os.environ["HERMES_INTERACTIVE"] = "1"
    _import("tools.terminal_tool").set_approval_callback(turn.person)
    agent = _import("run_agent").AIAgent(
        base_url=base,
        api_key="not-a-key",
        provider="custom",
        api_mode="chat_completions",
        model="scripted",
        enabled_toolsets=["terminal"],
        quiet_mode=True,
        skip_memory=True,
        skip_context_files=True,
        skip_background_review=True,
        platform="cli",
        session_db=_import("hermes_state").SessionDB(),
    )
    agent.run_conversation("run the commands")
    loaded = [name for name in manager._plugins if name in {"petasos", "a-asks"}]
    return {"loaded": loaded, "steps": turn.seen}


def main() -> None:
    sandbox_root()
    json.load(sys.stdin)
    with contextlib.redirect_stdout(sys.stderr):
        result = run()
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
