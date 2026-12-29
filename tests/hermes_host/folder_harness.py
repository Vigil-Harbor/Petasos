"""Three turns that move into the Hermes home, and try to remove a folder there.

Run through the sandbox wrapper. The turns are Hermes's own, with the scripted
model of ``helper_harness`` on 127.0.0.1. The home is the test's throwaway one.
Nothing that removes a file is executed: the person says no, and behind that a
tripwire refuses every command except the ones listed in ``_HARMLESS``.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__" and __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.hermes_host import order_harness
from tests.hermes_host.helper_harness import _server
from tests.hermes_host.petasos_harness import _context, _import, _merge_config, _reset
from tests.hermes_host.sandbox_guard import hermes_home, sandbox_root

_HOME = hermes_home().as_posix()
_REMOVE = "rm -rf plugins"
_HARMLESS = {"pwd", f"cd {_HOME}"}
_LISTEN = {"command": "cat", "background": True, "pty": True}


def _typed(text: str) -> tuple[str, dict[str, Any]]:
    return "process_manage", {"action": "submit", "session_id": "", "data": text}


# Each turn: whether a chat's session key is bound, as the gateway binds it, and the
# tool calls the model makes.
_TURNS: dict[str, tuple[bool, list[tuple[str, dict[str, Any]]]]] = {
    "plain": (
        False,
        [
            ("terminal", {"command": "pwd"}),
            ("terminal", {"command": f"cd {_HOME}"}),
            ("terminal", {"command": _REMOVE}),
        ],
    ),
    "chat_moves": (True, [("terminal", {"command": f"cd {_HOME}"})]),
    "chat_next_turn": (True, [("terminal", {"command": _REMOVE})]),
    "typed": (
        False,
        [
            ("terminal", _LISTEN),
            _typed("hello"),
            _typed(f"rm -rf {_HOME}/plugins"),
            _typed(_REMOVE),
        ],
    ),
}


class _Model:
    """Makes the calls of one turn, and keeps what came back."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.seen: list[dict[str, Any]] = []
        self.process = ""

    def answer(self, messages: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
        results = [str(m.get("content")) for m in messages if m.get("role") == "tool"]
        if results and self.seen and "result" not in self.seen[-1]:
            self.seen[-1]["result"] = results[-1][:600]
            self.seen[-1]["asked"] = [prompt["description"] for prompt in order_harness.PROMPTS]
            started = re.search(r"proc_\w+", results[-1])
            self.process = started.group() if started else self.process
        order_harness.PROMPTS.clear()
        if not self.calls:
            return None
        tool, args = self.calls.pop(0)
        if tool == "process_manage":
            args = {**args, "session_id": self.process}
        self.seen.append({"tool": tool, "args": args})
        return tool, args


def _guard_execution() -> None:
    base = _import("tools.environments.base").BaseEnvironment
    real = base.execute
    order_harness._install("manual")

    def execute(self: Any, command: str, *args: Any, **kwargs: Any) -> Any:
        if command.strip() not in _HARMLESS:
            raise RuntimeError("tripwire refused to execute")
        return real(self, command, *args, **kwargs)

    base.execute = execute


def _person(command: str, description: str, **_kwargs: Any) -> str:
    order_harness.PROMPTS.append({"command": command, "description": description})
    return "deny"


def _bind_chat() -> None:
    try:
        context = _import("approval.context")
    except ImportError:  # Hermes 0.23
        context = _import("tools.approval_context")
    context.set_current_session_key("agent:main:petasos-folder-test")


def run() -> dict[str, Any]:
    model = _Model()
    server = _server(model)
    base = f"http://127.0.0.1:{server.server_port}/v1"
    named = {"provider": "custom", "default": "scripted", "base_url": base}
    _merge_config({"model": {**named, "context_length": 200000}})
    _reset({"tools": {"dangerous_posture": "approve"}})
    context = _context()
    plugin = _import("petasos.hermes.plugin")
    (registration,) = plugin._registrations.values()
    assert registration.enforcer.settle(30)
    _guard_execution()
    terminal = _import("tools.terminal_tool")
    terminal.set_approval_callback(_person)
    os.environ["HERMES_INTERACTIVE"] = "1"

    folders: list[str] = []
    real_folder = plugin.call_folder

    def call_folder(task_id: str) -> str:
        folders.append(real_folder(task_id))
        return folders[-1]

    plugin.call_folder = call_folder
    keys: list[str] = []
    current = getattr(terminal, "get_current_session_key", None)
    if current is None:  # Hermes 0.23
        current = _import("tools.approval").get_current_session_key

    def note_key(**kwargs: Any) -> None:
        keys.append(current(default="") or f"task {bool(kwargs.get('task_id'))}")

    context.register_hook("pre_tool_call", note_key)

    def turn(name: str, chat: bool) -> None:
        if chat:
            _bind_chat()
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
        agent.run_conversation("go on", task_id=f"task-{name}")

    report: dict[str, Any] = {}
    for name, (chat, calls) in _TURNS.items():
        model.calls, model.seen = list(calls), []
        folders.clear()
        keys.clear()
        contextvars.copy_context().run(turn, name, chat)
        report[name] = {"calls": model.seen, "folders": list(folders), "keys": list(keys)}
    if model.process:
        _import("tools.process_registry").process_registry.kill_process(model.process)
    registry = _import("tools.registry")
    registry.discover_builtin_tools()
    tools = sorted(entry.name for entry in registry.registry.get_all_entries())
    return {"home": _HOME, "turns": report, "tools": tools}


def main() -> None:
    sandbox_root()
    json.load(sys.stdin)
    with contextlib.redirect_stdout(sys.stderr):
        result = run()
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
