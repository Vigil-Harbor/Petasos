"""Register Petasos with Hermes.

``register`` binds one enforcer's hooks on the context it was given and
translates. It does not decide a tool call. An empty block message is filled
in, because Hermes treats a block with no message as an allow.

Callbacks do not raise. ``pre_tool_call`` returns its own block when the
adapter fails, instead of relying on Hermes turning the exception into a
block: that host message includes the exception text, and the other hooks
fail open on an exception. One policy covers every hook.

Hermes keeps one plugin manager per resolved home and can serve several
homes in one process (``set_hermes_home_override``). A force reload unloads
a manager and calls ``register`` again. The table below is how a repeated
``register`` finds the enforcer it already built for that home.
"""

from __future__ import annotations

import json
import logging
import math
import sys
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from petasos.enforce import Allow, Approve, Block, Enforcer
from petasos.enforce.decisions import ANOTHER_PLUGIN
from petasos.enforce.types import ApprovalNotice, HostInfo, ToolCall
from petasos.hermes.guardrail import hermes_surface
from petasos.hermes.home import (
    display_path,
    profile_directories,
    resolve_hermes_config_path,
    spool_path,
    spool_rot_path,
)
from petasos.hermes.host import (
    GUARDIAN_NAME,
    approval_grant,
    approval_policy_command,
    approve_directive_available,
    command_judge,
    hermes_token,
    in_a_chat,
    load_redactor,
    managed_config_path,
    resolve_tool_call,
    rule_always_approved,
    subagent_hooks_available,
)
from petasos.hermes.invocation import command, fresh_shell_home
from petasos.hermes.managed import hook_timeout
from petasos.hermes.scanner_paths import environment_folders, scanner_paths
from petasos.hermes.settings import PLUGIN_ID, HermesSettings
from petasos.hermes.wheel import shared_wheels
from petasos.normalize import canonicalize_tool_name
from petasos.scanners.credentials import install_token_reader

if TYPE_CHECKING:
    from petasos.enforce.decisions import Decision
    from petasos.guard.surface import GuardrailSurface

logger = logging.getLogger("petasos.hermes")

HOOKS: tuple[str, ...] = (
    "pre_tool_call",
    "transform_tool_result",
    "post_tool_call",
    "on_session_start",
    "subagent_start",
    "subagent_stop",
    "pre_approval_request",
    "post_approval_response",
)

_EMPTY_BLOCK = "Petasos blocked this tool call."
_INTERNAL_BLOCK = "Petasos could not evaluate this tool call."

# See docs/architecture/rationale.md, "Hermes registration ownership".
_registrations: dict[str, _Registration] = {}
_registration_lock = threading.Lock()


# Ids one registration remembers, as many as the links to helpers a session store keeps by
# default. The one unused for longest goes first.
_MAX_IDS = 10_000
# How the ``task_id`` of every helper Hermes starts begins.
_HELPER_TASK = "sa-"


class PluginContext(Protocol):
    """The Hermes context methods ``register`` calls."""

    def get_config(self, key: str, default: object = None) -> object:
        """The stored setting, or ``default`` when it was never set."""
        ...

    def register_hook(self, name: str, handler: object) -> None:
        """Bind ``handler`` to the hook named ``name``."""
        ...


def _result_timeout() -> float | None:
    """Leave a fifth of Hermes's current hook deadline for hook bookkeeping."""
    try:
        timeout = hook_timeout()
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("invalid hook timeout")
    except Exception:
        # Whatever stops the read, the scan still runs: Hermes uses this
        # default when its configured value cannot be read.
        timeout = 30.0
    return timeout * 0.8 if timeout > 0 else None


def _home_key(ctx: object) -> str:
    """The home this context's manager was built for.

    Hermes stores that path on the manager and does not share a manager
    across homes. ``SdkHost`` has no manager and holds the path itself. A
    context with neither, a unit-test double, uses one shared key.
    """
    home = getattr(getattr(ctx, "_manager", ctx), "home_path", None)
    if home is None:
        return ""
    try:
        return str(Path(home).resolve())
    except (OSError, RuntimeError, ValueError):
        return str(home)


def _hook_callbacks(ctx: object, name: str) -> list[object]:
    """Callbacks already stored for ``name`` on this context's manager.

    Hermes keeps them on the manager. A test double keeps them on the context.
    """
    manager = getattr(ctx, "_manager", None)
    hooks = getattr(manager, "_hooks", None)
    if not isinstance(hooks, dict):
        hooks = getattr(ctx, "hooks", None)
    if not isinstance(hooks, dict):
        return []
    found = hooks.get(name)
    if isinstance(found, list):
        return list(found)
    return []


def _is_ours(callback: object) -> bool:
    return getattr(callback, "__func__", None) is _Registration.pre_tool_call


class _Registration:
    """Hooks and the enforcer for one Hermes home.

    The methods are what the manager calls. They read the table at call time,
    so a ``register`` after ``close`` starts on a new enforcer without leaving
    a second copy of the hooks on a manager that still has these methods.
    """

    def __init__(
        self, home_key: str, enforcer: Enforcer, source: HermesSettings, ctx: PluginContext
    ) -> None:
        self.home_key = home_key
        self.enforcer = enforcer
        self.source = source
        self.context = ctx
        # A helper's session maps to itself, any other id to its conversation.
        self._ids: dict[str, str] = {}
        self._ids_lock = threading.Lock()

    def conversation(
        self, session_id: str, *, root: str = "", task_id: str = "", helper: bool = False
    ) -> str:
        """The id Petasos keeps a conversation's risk, stop and approvals under.

        It is Hermes's ``conversation_id`` (``root``), which outlasts a turn's
        ``task_id`` and a compacted session's ``session_id``. A helper reports its
        parent's, so it is judged under its own first session instead. Its ``task_id``
        finds that again after it compacts or is continued. A call with only a
        ``task_id``, which ``execute_code`` makes on Hermes 0.23, belongs to the
        conversation last seen with that id.
        """
        name = session_id or task_id
        with self._ids_lock:
            known = self._ids.get(name, "")
            own = next((k for k in (known, self._ids.get(task_id, "")) if self._is_helper(k)), "")
            # A helper sent to another profile starts in the first one, so its start is not seen.
            if not own and (helper or task_id.startswith(_HELPER_TASK)):
                own = name
            key = own or root or known or name
            # The key goes last: it must not be forgotten before the ids that lead to it.
            for each in (session_id, task_id, own):
                # An ordinary conversation is found again from ``root``, so it is not stored.
                if each and (own or each != key):
                    self._remember(each, key)
        return key

    def _remember(self, name: str, key: str) -> None:
        """Store ``name`` as the newest id. The caller holds the lock."""
        self._ids.pop(name, None)
        self._ids[name] = key
        if len(self._ids) <= _MAX_IDS:
            return
        # A forgotten id would start clean, so every id of a stopped conversation goes last.
        spare = (n for n, k in self._ids.items() if not self._stopped(k))
        del self._ids[next(spare, next(iter(self._ids)))]

    def _is_helper(self, key: str) -> bool:
        return bool(key) and self._ids.get(key) == key

    def _stopped(self, session_id: str) -> bool:
        return self.enforcer.session_tier(session_id) == "tier3"

    def caller(self, task_id: object, ids: Mapping[str, object]) -> str:
        """The conversation a tool hook's ``ids`` belong to."""
        return self.conversation(
            _text(ids.get("session_id")),
            root=_text(ids.get("conversation_id")),
            task_id=_text(task_id),
        )

    def live(self) -> _Registration | None:
        """The registration serving this home now, if ``close`` has not dropped it."""
        return _registrations.get(self.home_key)

    def pre_tool_call(
        self,
        tool_name: str = "",
        args: object = None,
        task_id: str = "",
        **kwargs: object,
    ) -> dict[str, str] | None:
        reg = self.live()
        if reg is None:
            return {"action": "block", "message": _INTERNAL_BLOCK}
        try:
            name, resolved_args = resolve_tool_call(tool_name, args)
            call = _tool_call(name, resolved_args, reg.caller(task_id, kwargs), kwargs)
            return directive(reg.enforcer.tool_call(call))
        except Exception:
            logger.exception("Petasos pre_tool_call failed")
            return {"action": "block", "message": _INTERNAL_BLOCK}

    def before_run(
        self, tool_name: str = "", args: object = None, task_id: str = "", **kwargs: object
    ) -> str | None:
        """The result to give instead of running the tool, once Hermes is done asking."""
        reg = self.live()
        if reg is None:
            return json.dumps({"error": _INTERNAL_BLOCK})
        try:
            name, resolved_args = resolve_tool_call(tool_name, args)
            call = _tool_call(name, resolved_args, reg.caller(task_id, kwargs), kwargs)
            refusal = reg.enforcer.before_run(call)
            return None if refusal is None else json.dumps({"error": refusal.message})
        except Exception:
            logger.exception("Petasos before_run failed")
            return json.dumps({"error": _INTERNAL_BLOCK})

    def transform_tool_result(
        self,
        tool_name: str = "",
        args: object = None,
        result: object = None,
        task_id: str = "",
        **kwargs: object,
    ) -> str | None:
        reg = self.live()
        if reg is None:
            return None
        try:
            name, resolved_args = resolve_tool_call(tool_name, args)
            call = _tool_call(name, resolved_args, reg.caller(task_id, kwargs), kwargs)
            return reg.enforcer.tool_result(call, result, timeout=_result_timeout())
        except Exception:
            logger.exception("Petasos transform_tool_result failed")
            return None

    def post_tool_call(
        self,
        tool_name: str = "",
        args: object = None,
        result: object = None,
        task_id: str = "",
        duration_ms: object = 0,
        **kwargs: object,
    ) -> None:
        reg = self.live()
        if reg is None:
            return
        try:
            name, resolved_args = resolve_tool_call(tool_name, args)
            call = _tool_call(name, resolved_args, reg.caller(task_id, kwargs), kwargs)
            text = result if isinstance(result, str) else ""
            duration = duration_ms if type(duration_ms) is int else 0
            reg.enforcer.tool_finished(call, text, duration_ms=duration)
        except Exception:
            logger.exception("Petasos post_tool_call failed")

    def on_session_start(self, session_id: str = "", **kwargs: object) -> None:
        del kwargs
        reg = self.live()
        if reg is None:
            return
        try:
            reg.enforcer.session_started(session_id if isinstance(session_id, str) else "")
        except Exception:
            logger.exception("Petasos on_session_start failed")

    def subagent_start(
        self,
        parent_session_id: str = "",
        child_session_id: str = "",
        child_subagent_id: str = "",
        **kwargs: object,
    ) -> None:
        del kwargs
        reg = self.live()
        if reg is None:
            return
        try:
            reg.enforcer.subagent_started(
                reg.conversation(
                    _text(child_session_id), task_id=_text(child_subagent_id), helper=True
                ),
                reg.conversation(_text(parent_session_id)),
            )
        except Exception:
            logger.exception("Petasos subagent_start failed")

    def subagent_stop(self, child_session_id: str = "", **kwargs: object) -> None:
        del kwargs
        reg = self.live()
        if reg is None:
            return
        try:
            reg.enforcer.subagent_stopped(reg.conversation(_text(child_session_id)))
        except Exception:
            logger.exception("Petasos subagent_stop failed")

    def pre_approval_request(self, **kwargs: object) -> None:
        reg = self.live()
        if reg is None:
            return
        try:
            reg.enforcer.approval_requested(_notice(reg, kwargs, choice=None))
        except Exception:
            logger.debug("PETASOS_APPROVAL emit failed")

    def post_approval_response(self, **kwargs: object) -> None:
        reg = self.live()
        if reg is None:
            return
        try:
            reg.enforcer.approval_answered(_notice(reg, kwargs, choice=kwargs.get("choice")))
        except Exception:
            logger.debug("PETASOS_APPROVAL emit failed")

    def attach(self, ctx: PluginContext) -> None:
        """Bind these methods on ``ctx``. The caller has already checked."""
        ctx.register_hook("pre_tool_call", self.pre_tool_call)
        ctx.register_hook("transform_tool_result", self.transform_tool_result)
        ctx.register_hook("post_tool_call", self.post_tool_call)
        ctx.register_hook("on_session_start", self.on_session_start)
        _try_register(ctx, "subagent_start", self.subagent_start)
        _try_register(ctx, "subagent_stop", self.subagent_stop)
        ctx.register_hook("pre_approval_request", self.pre_approval_request)
        ctx.register_hook("post_approval_response", self.post_approval_response)
        # Only an SDK plugin's wrapper runs after Hermes's questions.
        wrap = getattr(ctx, "wrap_tool", None)
        if callable(wrap):
            wrap(self.before_run)


def directive(decision: Decision) -> dict[str, str] | None:
    """The Hermes directive for ``decision``. A block always carries a message."""
    if isinstance(decision, Allow):
        return None
    if isinstance(decision, Approve):
        message = decision.message.strip() if isinstance(decision.message, str) else ""
        payload = {"action": "approve", "message": message or _EMPTY_BLOCK}
        if decision.rule_key:
            payload["rule_key"] = decision.rule_key
        return payload
    if isinstance(decision, Block):
        message = decision.message.strip() if isinstance(decision.message, str) else ""
        return {"action": "block", "message": message or _EMPTY_BLOCK}
    return {"action": "block", "message": _INTERNAL_BLOCK}


def protected_paths() -> frozenset[str]:
    """Paths the agent must not modify, under the resolved Hermes home.

    The set is the profile config and env file, the plugin directory, the
    wheel a development install gives every profile, the event spool and its
    rotation, the profile pointer, and the same entries in every directory
    Hermes could load as a profile.
    Resolution follows ``HERMES_HOME`` when it is set, so a caller that has not pointed the
    process at a home is the one that falls through to the account default.
    """
    res = resolve_hermes_config_path()
    home = res.path.parent
    root = home.parent.parent if home.parent.name == "profiles" else home
    paths = [
        res.path,
        home / ".env",
        home / "plugins" / PLUGIN_ID,
        Path(spool_path(res)),
        Path(spool_rot_path(res)),
        root / "active_profile",
        root / "config.yaml",
        root / ".env",
        root / "plugins" / PLUGIN_ID,
        shared_wheels(root),
    ]
    managed = managed_config_path()
    if managed is not None:
        paths.append(Path(managed))
    # Exact entries only: the agent's own home can sit under profiles/, so the
    # directory itself is not protected. A directory without an identity
    # marker can still become a profile, so its settings files and its copy
    # of the plugin count too.
    for child in profile_directories(root):
        paths.extend(
            (
                child / "config.yaml",
                child / ".env",
                child / "plugins" / PLUGIN_ID,
                child / "petasos-enforcement.jsonl",
                child / "petasos-enforcement.jsonl.rot",
            )
        )
    return frozenset(str(path) for path in paths)


def guardrail_roots() -> frozenset[str]:
    """The Hermes home, and for a named profile the home above it."""
    home = resolve_hermes_config_path().path.parent
    root = home.parent.parent if home.parent.name == "profiles" else home
    return frozenset({str(home), str(root)})


def guardrail_surface() -> GuardrailSurface:
    """The command and path surface for the resolved Hermes home.

    The live plugin and Try it both call this, so a preview uses the same
    commands, paths and roots the enforcer uses. The scanner folders are
    labelled ``package`` paths and roots, not ``protected_paths()``: a write
    asks, while reading or running from them adds no session score.
    """
    scanner = scanner_paths()
    return hermes_surface(
        protected_paths(),
        guardrail_roots() | scanner,
        packages=scanner,
        environments=environment_folders(),
    )


def retry_command(scanner_id: str) -> str:
    """The command that repairs ``scanner_id``'s model for the resolved home. Never raises.

    ``--home`` is named when a fresh shell would not reach this home. A home
    that cannot be resolved gives the command without it.
    """
    tail = f"scanner add {scanner_id}"
    try:
        # Resolved as the CLI resolves ``--home``, so the command means the
        # same home from any folder and through any link.
        home = resolve_hermes_config_path().path.parent.resolve()
        return command(tail, registered=True, home=fresh_shell_home(home) or False)
    except Exception:
        return command(tail, registered=True, home=False)


def question_hidden_by() -> str:
    """Whose question Hermes could show instead of Petasos's, in words, or nothing.

    Hermes shows one question for each call: the first one asked, in the order of its
    list of checks. Petasos reads that list and never changes it. It cannot tell whether
    a check ahead of its own would ask, so any check there counts, and so does a list it
    cannot read.
    """
    key = str(resolve_hermes_config_path().path.parent.resolve())
    reg = _registrations.get(key)
    if hasattr(reg.context if reg else None, "wrap_tool"):
        # Hermes puts SDK plugins last, but ``before_run`` sees which question was answered.
        return ""
    checks = [] if reg is None else _hook_callbacks(reg.context, "pre_tool_call")
    if checks and _is_ours(checks[0]):
        return ""
    return _owner(checks[0]) if checks else ANOTHER_PLUGIN


def _owner(callback: object) -> str:
    """Who registered a check: the plugin by its folder, or Hermes's own shell hooks."""
    module = getattr(callback, "__module__", None)
    parts = module.split(".") if isinstance(module, str) else []
    if parts[:2] == ["agent", "shell_hooks"]:
        return "a shell hook in Hermes's settings"
    file = getattr(sys.modules.get(".".join(parts[:2])), "__file__", None)
    if parts[:1] != ["hermes_plugins"] or not isinstance(file, str):
        return ANOTHER_PLUGIN
    name = Path(file).parent.name
    return f"the plugin '{name}'" if name.isprintable() else ANOTHER_PLUGIN


def command_checker() -> str | None:
    """Read the active home's current context, after all plugins have loaded.

    No cached plugin status: a reload replaces the context on the registration.
    Older hosts and missing or raising runtime probes answer no.
    """
    try:
        key = str(resolve_hermes_config_path().path.parent.resolve())
        reg = _registrations.get(key)
        if reg is None:
            return None
        probe = getattr(reg.context, "has_plugin", None)
        return "Tirith" if callable(probe) and probe("tirith") else None
    except Exception:
        return None


# Hermes's own tools that reach a person or another agent. The terminal, browser
# and web tools are left to the guard and Hermes's approvals.
_SENDERS = frozenset(
    ["a2a_call", "a2a_orchestrate", "kanban_comment", "message_agent", "react_to_message"]
)
# Actions that carry no text to anyone. An action not named here counts as sending.
_CRON_KEEPS = frozenset(["list", "pause", "resume", "remove", "run", "cancel"])
_DISCORD_KEEPS = frozenset(
    ["list_guilds", "server_info", "list_channels", "channel_info", "list_roles", "member_info"]
    + ["search_members", "fetch_messages", "list_pins", "pin_message", "unpin_message"]
    + ["delete_message", "add_role", "remove_role"]
)


def _places(target: object) -> set[str]:
    """The places a cron delivery argument names. Blank is none, as in Hermes."""
    if target is None:
        return set()
    parts = target.split(",") if isinstance(target, str) else target
    named = parts if isinstance(parts, list | tuple) else [parts]
    return {str(part).strip().lower() for part in named} - {""}


def _job_sends(action: str, args: Mapping[str, object]) -> bool:
    """True when this call itself gives a scheduled job somewhere to deliver.

    A new job that names no place, or names its ``origin``, answers in the chat it
    was made from. Outside a chat Hermes saves the output on the machine.
    """
    if action in _CRON_KEEPS:
        return False
    delivers = _places(args.get("deliver"))
    away = (delivers | _places(args.get("failure_deliver"))) - {"local"}
    if away - {"origin"}:
        return True
    return (bool(away) or (action != "update" and not delivers)) and in_a_chat()


def sends(tool_name: str, args: Mapping[str, object]) -> bool:
    """True when this call to one of Hermes's own tools reaches someone."""
    if tool_name.startswith("mcp__"):
        return False
    name = canonicalize_tool_name(tool_name)
    given = args.get("action")
    action = given if isinstance(given, str) else ""
    if name == "cronjob_manage":
        return _job_sends(action, args)
    if name in ("discord", "discord_admin"):
        return action not in _DISCORD_KEEPS
    return name in _SENDERS


def host_info() -> HostInfo:
    """What this Hermes process can answer. Callables are read on each decision.

    ``host_id`` is the stable product id. Hermes does not expose a separate
    installation id, and a hash of the home would change the session token
    when the profile changes.
    """
    redactor = load_redactor()
    return HostInfo(
        host_id="petasos",
        approve_directive=approve_directive_available(),
        approval_grant=approval_grant,
        rule_always_approved=rule_always_approved,
        command_judge=command_judge,
        approval_policy_command=approval_policy_command,
        command_checker=command_checker,
        command_prompt_name="Hermes",
        command_guardian_name=GUARDIAN_NAME,
        subagent_hooks=subagent_hooks_available(),
        redactor=redactor if callable(redactor) else None,
        display_path=display_path,
        protected_paths=protected_paths,
        guardrail_surface=guardrail_surface,
        retry_command=retry_command,
        sends=sends,
        question_hidden_by=question_hidden_by,
    )


def _tool_call(
    tool_name: object,
    args: object,
    session: str,
    kwargs: Mapping[str, object],
) -> ToolCall:
    """Hook arguments as a tool call. The mapping is copied, not reused."""
    if isinstance(args, Mapping):
        copied: Mapping[str, object] = dict(args)
    else:
        copied = {}
    turn = kwargs.get("turn_id")
    call_id = kwargs.get("tool_call_id")
    host_session = kwargs.get("session_id")
    return ToolCall(
        tool=tool_name if isinstance(tool_name, str) else "",
        args=copied,
        session=session,
        turn_id=turn if isinstance(turn, str) else None,
        tool_call_id=call_id if isinstance(call_id, str) else None,
        host_session=host_session if isinstance(host_session, str) else None,
        agent=kwargs.get("_agent"),
    )


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _notice(reg: _Registration, fields: Mapping[str, object], *, choice: object) -> ApprovalNotice:
    raw_keys = fields.get("pattern_keys")
    if isinstance(raw_keys, (list, tuple)):
        keys = tuple(item for item in raw_keys if isinstance(item, str))
    else:
        keys = ()
    stored = None if choice is None else choice if isinstance(choice, str) else str(choice)
    decided = fields.get("decided_by")
    return ApprovalNotice(
        command=_text(fields.get("command")),
        description=_text(fields.get("description")),
        pattern_key=_text(fields.get("pattern_key")),
        pattern_keys=keys,
        session_key=_text(fields.get("session_key")),
        session_id=_text(fields.get("session_id")),
        surface=_text(fields.get("surface")),
        turn_id=_text(fields.get("turn_id")),
        tool_call_id=_text(fields.get("tool_call_id")),
        choice=stored,
        decided_by=decided if isinstance(decided, str) else None,
        coalesced=fields.get("coalesced") is True,
        conversation=reg.conversation(_text(fields.get("session_id"))),
    )


def _try_register(ctx: PluginContext, name: str, handler: object) -> None:
    try:
        ctx.register_hook(name, handler)
    except Exception as exc:
        logger.warning("register_hook(%s) rejected by host — skipping: %s", name, exc)


def _log_resolution() -> None:
    """The home and the config file this call bound to.

    During ``register`` Hermes has the manager's home as the context-local
    override, so the path is that home's ``config.yaml``. Plugin settings
    live in that file.
    """
    res = resolve_hermes_config_path()
    logger.info("PETASOS_ARMED_RESOLUTION tier=%s path=%s", res.tier, res.path)
    if res.tier == "override" and not res.path.is_absolute():
        logger.warning(
            "PETASOS_ARMED_RESOLUTION_WARNING tier=override path=%s reason=not_absolute",
            res.path,
        )


def _already_bound(ctx: object) -> bool:
    return any(_is_ours(callback) for callback in _hook_callbacks(ctx, "pre_tool_call"))


def register(ctx: PluginContext) -> None:
    """Bind hooks on ``ctx`` and reuse the enforcer already built for its home.

    A second call on a manager that still has the hooks does not add another
    copy. A call after Hermes has unloaded those hooks binds them again and
    does not build another enforcer.
    """
    # Scanners below this layer read the Hugging Face token through Hermes.
    install_token_reader(hermes_token)
    key = _home_key(ctx)
    created = False
    attached = False
    with _registration_lock:
        reg = _registrations.get(key)
        if reg is None:
            source = HermesSettings(ctx)
            from petasos.hermes.scanner_setup import host_registry
            from petasos.scanners.registry import REGISTRY

            enforcer = Enforcer(
                source, host=host_info(), spool_path=spool_path(), registry=host_registry(REGISTRY)
            )
            reg = _Registration(key, enforcer, source, ctx)
            _registrations[key] = reg
            created = True
        try:
            reg.context = ctx
            reg.source.use(ctx)
            if not _already_bound(ctx):
                reg.attach(ctx)
                attached = True
            if created:
                reg.enforcer.start()
        except Exception:
            if created:
                del _registrations[key]
                reg.enforcer.close()
            raise
    if created or attached:
        _log_resolution()
        if created:
            logger.info(
                "PETASOS_HOST_CAPS approve_directive=%s subagent_hooks=%s",
                "available" if approve_directive_available() else "unavailable",
                "available" if subagent_hooks_available() else "unavailable",
            )
    _register_cli(ctx)


def _register_cli(ctx: object) -> None:
    """Offer ``hermes petasos`` when the host can register a command.

    A missing call, or a host that rejects the registration, is logged and
    ignored. Hook registration has already finished, so enforcement still starts.
    """
    register = getattr(ctx, "register_cli_command", None)
    if not callable(register):
        logger.info("PETASOS_CLI unavailable: this Hermes has no register_cli_command")
        return
    try:
        from petasos.hermes.commands import install_registered_cli, run_registered

        register(
            "petasos",
            "Check Petasos and update its settings.",
            install_registered_cli,
            run_registered,
            "Doctor, a file refresh, and settings migration for an installed Petasos plugin.",
        )
    except Exception as exc:
        logger.warning("PETASOS_CLI rejected: %s", exc)


def close() -> None:
    """Stop every registered enforcer. A later ``register`` starts a new one."""
    with _registration_lock:
        regs = list(_registrations.values())
        _registrations.clear()
    for reg in regs:
        reg.enforcer.close()
