"""Connect Petasos to Hermes 1.1 and later through Hermes's plugin SDK.

The directory beside this one serves every Hermes from 0.23.1 with the older
``register(ctx)`` entry. Both run the same adapter in the petasos package.

Hermes installs this directory and the package separately, so the package can
be missing, too old or broken. Hermes only logs a plugin that fails to load,
and the agent then runs unchecked while the plugin list says enabled. So
nothing here raises: whatever goes wrong ends with tool calls blocked and a
``hermes petasos`` that says why.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from hermes_sdk import CliArgument, CliResult, Plugin, approval, session, subagent, tool
from hermes_sdk.hooks import ReplaceResult, RequestApproval, ToolBlock
from hermes_sdk.middleware import Return, tool_execution

plugin = Plugin()

_HOME = Path(__file__).absolute().parents[2]
_PROFILE = _HOME.name if _HOME.parent.name == "profiles" else "default"
_SOURCE = "https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos-sdk"

# What setup leaves: the running adapter under "host", or why there is none under "problem".
_state = {}


def _fail(exc):
    """Remember why Petasos cannot run. The first cause is the one worth reading."""
    if "problem" in _state:
        return
    _state["problem"] = (
        f"Petasos is turned on for the Hermes profile {_PROFILE} ({_HOME}) but cannot check "
        f"anything, because its petasos package is missing, too old or broken "
        f"({type(exc).__name__}: {exc}). Until that is fixed, it blocks every tool call. "
        f"Run hermes -p {_PROFILE} plugins install {_SOURCE} --enable --yes-deps --force "
        "and restart Hermes. If this message comes back, report it at "
        "https://github.com/Vigil-Harbor/Petasos/issues. To work without Petasos, run "
        f"hermes -p {_PROFILE} plugins disable petasos and restart Hermes. On a machine where "
        "an administrator pinned Petasos on, ask them instead."
    )
    logging.getLogger("petasos.hermes").error("%s", _state["problem"])


@plugin.setup
def start(ctx):
    """Build the adapter for the profile Hermes is loading this plugin for."""
    try:
        from petasos.hermes.plugin import register as bind
        from petasos.hermes.sdk import SdkHost

        host = SdkHost(ctx.services.settings)
        bind(host)
        _state["host"] = host
    except BaseException as exc:
        _fail(exc)


def _paused(ctx):
    """Whether the person turned Petasos off. They already chose to run unchecked."""
    try:
        return ctx.services.settings.get("enabled", True) is False
    except Exception:
        return False


def _deliver(name, event):
    host = _state.get("host")
    return None if host is None else host.deliver(name, event)


@plugin.on(tool.before_call)
def before_call(ctx, event):
    """Allow, block or ask about one tool call."""
    if "host" not in _state:
        problem = _state.get("problem") or "Petasos has not started, so it blocks this tool call."
        return None if _paused(ctx) else ToolBlock(problem)
    answer = _deliver("pre_tool_call", event)
    if answer is None:
        return None
    if answer["action"] == "approve":
        return RequestApproval(answer["message"], answer.get("rule_key"))
    return ToolBlock(answer["message"])


@plugin.middleware(tool_execution)
def before_run(ctx, event, next_call):
    """Refuse a guardrail change when nobody said yes to Petasos's own question about it."""
    refusal = _deliver("before_run", event)
    return next_call() if refusal is None else Return(refusal)


@plugin.on(tool.transform_result)
def transform_result(ctx, event):
    """Put a warning above a tool result, or replace it."""
    text = _deliver("transform_tool_result", event)
    return None if text is None else ReplaceResult(text)


@plugin.on(tool.finished)
def finished(ctx, event):
    """Record how a tool call ended."""
    _deliver("post_tool_call", event)


@plugin.on(session.started)
def session_started(ctx, event):
    """Record a new conversation."""
    _deliver("on_session_start", event)


@plugin.on(subagent.started)
def subagent_started(ctx, event):
    """Tie a helper to the conversation that started it."""
    _deliver("subagent_start", event)


@plugin.on(subagent.stopped)
def subagent_stopped(ctx, event):
    """Let go of a helper that has finished."""
    _deliver("subagent_stop", event)


@plugin.on(approval.requested)
def approval_requested(ctx, event):
    """Record a question Hermes is about to ask."""
    _deliver("pre_approval_request", event)


@plugin.on(approval.resolved)
def approval_resolved(ctx, event):
    """Record how a question was answered."""
    _deliver("post_approval_response", event)


def _declare(command):
    arguments = tuple(CliArgument(**argument) for argument in command.arguments)

    @plugin.cli_command(command.name, command.help, arguments=arguments)
    def run(ctx, values):
        return CliResult(status=command.run(values))


try:
    from petasos.hermes.sdk import commands

    _commands = commands()
except BaseException as exc:
    _fail(exc)

    # What the real doctor takes, so a script that runs it still gets an answer.
    _options = (
        CliArgument("--home"),
        CliArgument("--profile"),
        CliArgument("--json", flag=True),
        CliArgument("--verbose", flag=True),
    )

    @plugin.cli_command("petasos", "Say why Petasos cannot run.")
    @plugin.cli_command("petasos doctor", "Say why Petasos cannot run.", arguments=_options)
    def _explain(ctx, values):
        problem = _state["problem"]
        if not values.get("json"):
            return CliResult(problem, 2)
        report = {
            "verdict": "not_protected",
            "exit_code": 2,
            "summary": problem,
            "home": str(_HOME),
            "checks": [{"id": "plugin_load", "status": "fail", "summary": problem}],
            "suggestions": [],
        }
        return CliResult(json.dumps(report, indent=2), 2)
else:
    for _command in _commands:
        _declare(_command)
