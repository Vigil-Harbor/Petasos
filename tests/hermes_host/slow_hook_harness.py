"""What Hermes does when the hook that sees a tool call or its result is too slow.

Run through the sandbox wrapper. The only plugin is a stand-in whose hooks sleep
while a file with their name exists. It marks every result it sees. The tool
calls go through Hermes's own dispatcher and write a real file when they run.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

if __name__ == "__main__" and __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.hermes_host.petasos_harness import _import
from tests.hermes_host.sandbox_guard import hermes_home, sandbox_root

_SLEEP = """import pathlib, time
HERE = pathlib.Path(__file__).parent
def wait(name):
    if (HERE / name).exists():
        with (HERE / f"{name}_started").open("a") as started:
            started.write("x")
        time.sleep(float((HERE / name).read_text()))
"""
_ENTRIES = {
    "native": """
def result(result='', **_):
    wait('result')
    return result + ' [seen]'
def register(ctx):
    ctx.register_hook('pre_tool_call', lambda **_: wait('check'))
    ctx.register_hook('transform_tool_result', result)
""",
    "sdk": """
from hermes_sdk import Plugin, tool
from hermes_sdk.hooks import ReplaceResult
plugin = Plugin()
@plugin.on(tool.before_call)
def before_call(ctx, event):
    wait('check')
@plugin.on(tool.observe_call)
def observe_call(ctx, event):
    wait('observe')
@plugin.on(tool.transform_result)
def transform_result(ctx, event):
    wait('result')
    return ReplaceResult(str(event.result) + ' [seen]')
""",
}


def _install(kind: str, plugin: Path) -> None:
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text(_SLEEP + _ENTRIES[kind], "utf-8")
    needs = "requires_hermes: '>=1.1.0'\n" if kind == "sdk" else ""
    (plugin / "plugin.yaml").write_text(
        f"name: slow\nversion: '1'\ndescription: x\n{needs}provides_hooks:\n"
        "  - pre_tool_call\n  - transform_tool_result\n",
        "utf-8",
    )
    config = _import("hermes_cli.config")
    loaded = config.load_config()
    loaded.setdefault("plugins", {}).update(enabled=["slow"], hook_callback_timeout=0.5)
    config.save_config(loaded)


def run(kind: str, *, only: str = "") -> dict[str, Any]:
    """Every step, or the one call ``only`` in a process that starts on the same home."""
    plugin = hermes_home() / "plugins" / "slow"
    if not only:
        _install(kind, plugin)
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
            "result_seen": "[seen]" in str(answer),
            "took": round(time.monotonic() - began, 1),
            "answer": str(answer)[:300],
        }

    if only:
        write(only)
        return {"error": error, "calls": calls}
    write("quick")
    if kind == "sdk":
        (plugin / "observe").write_text("3", "utf-8")
        write("slow_observer")
        (plugin / "observe").unlink()
    (plugin / "result").write_text("3", "utf-8")
    write("slow_result")
    (plugin / "result").unlink()
    time.sleep(4)
    write("next_result")
    slow = plugin / "check"
    slow.write_text("3", "utf-8")
    write("slow")
    minute = time.monotonic() + manager._hook_timeout_suppression_seconds
    slow.unlink()
    time.sleep(4)  # The slow hook has finished, and it would be quick now.
    write("next")
    write("other_conversation", "two")
    other = subprocess.run(
        [sys.executable, __file__],
        input=json.dumps({"kind": kind, "only": "other_process"}),
        stdout=subprocess.PIPE,
        text=True,
        check=True,
        timeout=60,
    )
    calls |= json.loads(other.stdout)["calls"]
    time.sleep(minute - 5 - time.monotonic())
    write("before_a_minute")
    time.sleep(minute + 1 - time.monotonic())
    write("after_a_minute")
    # A hook that never comes back, with the minute cut out.
    manager._hook_timeout_suppression_seconds = 0
    (plugin / "check_started").unlink()
    slow.write_text("20", "utf-8")
    for count in range(5):
        write(f"hung_{count}")
    slow.unlink()
    hung = len((plugin / "check_started").read_text())
    time.sleep(21)
    write("hung_then_done")
    return {"error": error, "calls": calls, "hung_workers": hung}


def main() -> None:
    sandbox_root()
    json.dump(run(**json.load(sys.stdin)), sys.stdout)


if __name__ == "__main__":
    main()
