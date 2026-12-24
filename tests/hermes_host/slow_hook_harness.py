"""What Hermes does with tool calls whose ``pre_tool_call`` hook is too slow.

Run through the sandbox wrapper. The only plugin is a stand-in that sleeps
while a file exists. The tool calls go through Hermes's own dispatcher and
write a real file when they run.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

if __name__ == "__main__" and __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.hermes_host.petasos_harness import _import
from tests.hermes_host.sandbox_guard import hermes_home, sandbox_root

_SLEEP = """import pathlib, time
SLOW = pathlib.Path(__file__).with_name("slow")
def wait():
    if SLOW.exists():
        time.sleep(float(SLOW.read_text()))
"""
_ENTRIES = {
    "native": "def register(ctx):\n    ctx.register_hook('pre_tool_call', lambda **_: wait())\n",
    "sdk": (
        "from hermes_sdk import Plugin, tool\n"
        "plugin = Plugin()\n"
        "@plugin.on(tool.before_call)\n"
        "def before_call(ctx, event):\n    wait()\n"
    ),
}


def run(kind: str) -> dict[str, Any]:
    plugin = hermes_home() / "plugins" / "slow"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text(_SLEEP + _ENTRIES[kind], "utf-8")
    needs = "requires_hermes: '>=1.1.0'\n" if kind == "sdk" else ""
    (plugin / "plugin.yaml").write_text(
        f"name: slow\nversion: '1'\ndescription: x\n{needs}provides_hooks:\n  - pre_tool_call\n",
        "utf-8",
    )
    config = _import("hermes_cli.config")
    loaded = config.load_config()
    loaded.setdefault("plugins", {}).update(enabled=["slow"], hook_callback_timeout=0.5)
    config.save_config(loaded)
    manager = _import("hermes_cli.plugins").get_plugin_manager()
    manager.discover_and_load()
    error = manager._plugins["slow"].error
    calls: dict[str, Any] = {}

    def write(name: str, session: str = "one") -> None:
        path = hermes_home() / f"{name}.txt"
        began = time.monotonic()
        answer = _import("model_tools").handle_function_call(
            "write_file",
            {"path": str(path), "content": "ran"},
            task_id=session,
            session_id=session,
            tool_call_id=name,
        )
        calls[name] = {
            "ran": path.exists(),
            "took": round(time.monotonic() - began, 1),
            "answer": str(answer)[:300],
        }

    slow = plugin / "slow"
    write("quick")
    slow.write_text("3", "utf-8")
    write("slow")
    slow.unlink()
    time.sleep(4)  # The slow hook has finished, and it would be quick now.
    write("next")
    write("other_conversation", "two")
    time.sleep(manager._hook_timeout_suppression_seconds - 10)
    write("before_a_minute")
    time.sleep(10)
    write("after_a_minute")
    # A hook that never comes back, with the minute cut out.
    manager._hook_timeout_suppression_seconds = 0
    slow.write_text("20", "utf-8")
    for count in range(5):
        write(f"hung_{count}")
    slow.unlink()
    time.sleep(21)
    write("hung_then_done")
    return {"error": error, "calls": calls}


def main() -> None:
    sandbox_root()
    json.dump(run(json.load(sys.stdin)["kind"]), sys.stdout)


if __name__ == "__main__":
    main()
