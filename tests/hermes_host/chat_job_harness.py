"""One process in which a chat and a terminal each set up the same scheduled job.

Run through the sandbox wrapper. The gateway's own per-turn function marks each
chat, without a gateway or an account. The job's message holds a made-up key. The
job tool is replaced by a note of the chat Hermes would answer in: no job is stored.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

if __name__ == "__main__" and __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.hermes_host.petasos_harness import _import, _reset
from tests.hermes_host.sandbox_guard import hermes_home, sandbox_root

# Not a key of any issuer: its checksum is made up.
_KEY = "Use gh" + "p_aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5 to push."
_SESSIONS = ("telegram", "discord", "slack", "terminal")
_DELIVERIES: dict[str, dict[str, str]] = {
    "unnamed": {},
    "origin": {"deliver": "origin"},
    "local": {"deliver": "local"},
}
_REACHED: list[Any] = []


def _spool() -> list[dict[str, Any]]:
    path = hermes_home() / "petasos-enforcement.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [json.loads(line) for line in lines]


def _enter_chat(platform_name: str) -> None:
    """Mark this context as a turn from a chat, as the gateway does for each message."""
    session = _import("gateway.session")
    platform = _import("gateway.config").Platform(platform_name)
    source = session.SessionSource(platform=platform, chat_id="1234", user_id="7")
    turn = session.SessionContext(
        source=source,
        connected_platforms=[platform],
        home_channels={},
        session_key="chat",
        session_id="chat",
    )
    runner = SimpleNamespace(adapters={})
    _import("gateway.run").GatewayRunner._set_session_env(runner, turn)


def _job(session: str, delivery: str) -> dict[str, Any]:
    if session != "terminal":
        _enter_chat(session)
    arguments = {
        "action": "create",
        "schedule": "every day at 9",
        "prompt": _KEY,
        **_DELIVERIES[delivery],
    }
    call_id = f"{session}-{delivery}"
    before = len(_spool())
    _REACHED.clear()

    def ask() -> Any:
        return _import("model_tools").handle_function_call(
            "cronjob_manage",
            dict(arguments),
            task_id=call_id,
            session_id=call_id,
            tool_call_id=call_id,
        )

    # The agent runs a tool in a worker thread, through this function of Hermes's.
    carried = _import("agent.tool_executor").propagate_context_to_thread(ask)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(carried).result(60)
    return {
        "arguments": {**arguments, "prompt": "(the key)"},
        "let_through": bool(_REACHED),
        "answers_in": _REACHED[0] if _REACHED else None,
        "answer": str(answer),
        "recorded": [event.get("decision") or event["event_type"] for event in _spool()[before:]],
    }


def _page(delivery: str) -> dict[str, Any]:
    """What Try it says of the same call."""
    from petasos.hermes.dashboard.playground import try_input
    from petasos.hermes.dashboard.scope import load_home
    from petasos.hermes.host import load_redactor

    arguments = {
        "action": "create",
        "schedule": "every day at 9",
        "prompt": _KEY,
        **_DELIVERIES[delivery],
    }
    stored = load_home(hermes_home()).stored
    redactor: Any = load_redactor()
    body = asyncio.run(
        try_input(stored, tool="cronjob_manage", arguments=arguments, redactor=redactor)
    )
    return {"outcome": body["outcome"], "message": body["message"]}


def _note(_arguments: Any, **_kwargs: Any) -> str:
    _REACHED.append(_import("cron.job_args")._origin_from_env() or "no chat")
    return json.dumps({"noted": True})


def run() -> dict[str, Any]:
    for name in ("HERMES_PLATFORM", "HERMES_EXEC_ASK"):
        os.environ.pop(name, None)
    _reset({})
    _import("hermes_cli.plugins").get_plugin_manager().discover_and_load()
    from petasos.hermes import plugin

    (registration,) = plugin._registrations.values()
    assert registration.enforcer.settle(60)
    _import("model_tools")
    _import("tools.registry").registry.get_entry("cronjob_manage").handler = _note
    return {
        "live": {
            session: {
                delivery: contextvars.copy_context().run(_job, session, delivery)
                for delivery in _DELIVERIES
            }
            for session in _SESSIONS
        },
        "page": {delivery: _page(delivery) for delivery in _DELIVERIES},
    }


def main() -> None:
    sandbox_root()
    json.load(sys.stdin)
    json.dump(run(), sys.stdout)


if __name__ == "__main__":
    main()
