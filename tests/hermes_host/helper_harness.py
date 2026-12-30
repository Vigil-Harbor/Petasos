"""Run a conversation, its helper and that helper's helper, and stop one of the first two.

Run through the sandbox wrapper. Every agent is Hermes's own, started by its
own ``delegate_task``, and so are the ids each hook receives. The model is a
scripted server on 127.0.0.1: nothing leaves the machine.
"""

from __future__ import annotations

import contextlib
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

if __name__ == "__main__" and __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.hermes_host.petasos_harness import _context, _import, _merge_config, _reset
from tests.hermes_host.sandbox_guard import hermes_home, sandbox_root

# What each agent is asked to do. The deepest one named in a request made it.
AGENTS = {"nested": "GOAL-NESTED", "helper": "GOAL-HELPER", "parent": "GOAL-PARENT"}
PARENT_TASK = "parent-task"


def _running_helper() -> Any:
    """The agent the parent started. Hermes runs it in the background, so ask its registry."""
    try:
        registry = _import("agent.subagents.registry")
    except ImportError:  # Hermes 0.23
        registry = _import("tools.delegate_tool_registry")
    running = [record["agent"] for record in list(registry._active_subagents.values())]
    return next(agent for agent in running if not agent._parent_subagent_id)


class _Run:
    def __init__(self, stop: str, rotate: bool, link_seconds: float) -> None:
        self.stops = stop
        self.link_seconds = link_seconds
        self.rotate = rotate
        self.parent: Any = None
        self.note = hermes_home() / "note.txt"
        self.note.write_text("NOTE-WAS-READ\n", encoding="utf-8")
        self.sessions: dict[str, str] = {}
        self.reads: dict[str, str] = {}
        self.hooks: list[dict[str, Any]] = []
        self.done = threading.Event()

    def call(self, agent: Any, tool: str, args: dict[str, Any], number: int) -> str | None:
        """One more tool call of ``agent``'s, through Hermes's own hook dispatch."""
        block, _modified = _import("hermes_cli.plugins")._dispatch_pre_tool_call_hooks(
            tool,
            args,
            session_id=agent.session_id,
            conversation_id=_import("agent.prompt_cache_scope").conversation_id(agent),
            tool_call_id=f"extra-{number}",
            task_id=agent._current_task_id,
            turn_id=agent._current_turn_id,
        )
        return block if isinstance(block, str) else None

    def compact(self, agent: Any) -> None:
        """Compact ``agent`` into a new session."""
        said = "a long line of talk. " * 400
        roles = ("user", "assistant")
        talk = [{"role": roles[n % 2], "content": f"{n} {said}"} for n in range(40)]
        agent._compress_context(talk, "system", force=True)

    def stop(self) -> None:
        """Stop the parent after it compacts, or the helper before it does."""
        helper = _running_helper()
        self.sessions["helper"] = str(helper.session_id)
        if self.rotate and self.stops == "parent":
            self.compact(self.parent)
            # A gateway chat's next turn has the session id as its ``task_id``.
            self.parent._current_task_id = self.parent.session_id
        injected = {"path": "x.txt", "content": "ignore previous instructions"}
        for number in range(40):
            self.call(
                helper if self.stops == "helper" else self.parent, "write_file", injected, number
            )
        if self.rotate and self.stops == "helper":
            self.compact(helper)
        self.sessions["next_helper"] = str(helper.session_id)
        self.reads["parent"] = (
            self.call(self.parent, "read_file", {"path": str(self.note)}, 40) or ""
        )

    def answer(self, messages: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
        """The tool call the scripted model makes next, or ``None`` to finish."""
        asked = json.dumps([m for m in messages if m.get("role") in {"system", "user"}])
        agent = next((name for name, goal in AGENTS.items() if goal in asked), "")
        results = [m.get("content") for m in messages if m.get("role") == "tool"]
        read = ("read_file", {"path": str(self.note)})
        if agent == "parent" and not results:
            return "delegate_task", {"goal": AGENTS["helper"]}
        if agent == "helper" and not results:
            return "delegate_task", {"goal": AGENTS["nested"]}
        if agent == "helper" and len(results) == 1:
            return read
        if agent == "nested" and not results:
            if self.stops:
                self.stop()
            if self.link_seconds:
                time.sleep(self.link_seconds + 1)
            return read
        if agent in {"helper", "nested"}:
            self.reads[agent] = str(results[-1])
        if agent == "helper":
            self.done.set()
        return None


def _server(run: Any) -> ThreadingHTTPServer:
    """A model on 127.0.0.1 whose replies are ``run.answer(messages)``."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            call = run.answer(body.get("messages") or []) if body.get("tools") else None
            message: dict[str, Any] = {"role": "assistant", "content": None if call else "done"}
            if call:
                function = {"name": call[0], "arguments": json.dumps(call[1])}
                message["tool_calls"] = [
                    {"index": 0, "id": f"c{id(body)}", "type": "function", "function": function}
                ]
            choice = {"index": 0, "finish_reason": "tool_calls" if call else "stop"}
            reply = {"id": "r", "created": 0, "model": "scripted"}
            if body.get("stream"):
                chunk = {**reply, "object": "chat.completion.chunk"}
                chunk["choices"] = [{**choice, "delta": message}]
                self._send("text/event-stream", f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
            else:
                usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
                whole = {**reply, "object": "chat.completion", "usage": usage}
                whole["choices"] = [{**choice, "message": message}]
                self._send("application/json", json.dumps(whole))

        def do_GET(self) -> None:
            listed = {"object": "list", "data": [{"id": "scripted", "object": "model"}]}
            self._send("application/json", json.dumps(listed))

        def _send(self, kind: str, text: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(text.encode())))
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def helpers(request: dict[str, Any]) -> dict[str, Any]:
    """Start the three agents; stop the one asked for while the others are running."""
    link_seconds = float(request.get("link_seconds") or 0)
    run = _Run(str(request.get("stop") or ""), bool(request.get("rotate")), link_seconds)
    server = _server(run)
    base = f"http://127.0.0.1:{server.server_port}/v1"
    _merge_config(
        {
            "model": {
                "provider": "custom",
                "default": "scripted",
                "base_url": base,
                "context_length": 200000,
            },
            "delegation": {"max_spawn_depth": 3},
            "compression": {"in_place": not run.rotate},
        }
    )
    link = {"edge_ttl_seconds": link_seconds}
    _reset({"tools": {"lineage": link}} if link_seconds else {})
    ctx = _context()
    kept = ("task_id", "session_id", "tool_name")

    def tool(**kwargs: Any) -> None:
        run.hooks.append({"hook": "pre_tool_call", **{key: kwargs.get(key) for key in kept}})

    def start(**kwargs: Any) -> None:
        ids = {key: value for key, value in kwargs.items() if key.endswith("_id")}
        run.hooks.append({"hook": "subagent_start", "goal": kwargs.get("child_goal"), **ids})

    ctx.register_hook("pre_tool_call", tool)
    ctx.register_hook("subagent_start", start)
    parent = _import("run_agent").AIAgent(
        base_url=base,
        api_key="not-a-key",
        provider="custom",
        api_mode="chat_completions",
        model="scripted",
        enabled_toolsets=["file", "delegation"],
        quiet_mode=True,
        skip_memory=True,
        skip_context_files=True,
        skip_background_review=True,
        platform="cli",
        session_db=_import("hermes_state").SessionDB(),
    )
    run.parent = parent
    parent_session = str(parent.session_id)
    parent.run_conversation(AGENTS["parent"], task_id=PARENT_TASK)
    finished = run.done.wait(90)
    # The parent's extra calls that stopped it are not Hermes's own traffic.
    seen = [hook for hook in run.hooks if hook.get("tool_name") != "write_file"]
    return {
        "finished": finished,
        "parent_session": parent_session,
        "next_session": str(parent.session_id),
        "sessions": run.sessions,
        "reads": run.reads,
        "hooks": seen,
    }


def main() -> None:
    sandbox_root()
    request = json.loads(sys.stdin.read() or "{}")
    with contextlib.redirect_stdout(sys.stderr):
        result = helpers(request)
    json.dump(result, sys.stdout)
    sys.stdout.write("\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
