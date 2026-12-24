# One file: finding a guarded change, asking about it and remembering the answer.
"""Decide a recognised guardrail change, and record it.

The rule key is ``petasos.guardrail.<generation>.<session>``. Each ask uses a
new generation, so a Hermes "always" entry, which is stored as
``plugin_rule:`` plus that key, cannot match a later ask or another session.
A "session" or "always" answer is remembered here, on the enforcer's clock,
for ``tools.self_change_minutes``. While that grant is live the enforcer does
not ask again. When it expires, the next ask uses a new generation.

A grant covers later changes of the same kind only: a person who agreed to a
settings change has not agreed to one of the plugin. A command the guard could
not read is asked about too, and every answer to that covers the one call.
"""

from __future__ import annotations

import logging
import shlex
import threading
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from petasos.config.schema import to_mapping
from petasos.enforce.approvals import redact_display_text
from petasos.enforce.decisions import ANOTHER_PLUGIN, ONE_CALL, Approve, Block, Decision, not_shown
from petasos.enforce.types import CommandJudge
from petasos.guard.bounds import UNREAD_KIND, start_step
from petasos.guard.guardrail import CheckFailure, recognize
from petasos.guard.surface import GuardrailHit, GuardrailSurface
from petasos.guard.tools import _READ_ONLY_CANON
from petasos.guard.uploads import RULE_ID as UPLOAD_RULE
from petasos.limits import MAX_PARAM_TEXT_LEN
from petasos.normalize import canonicalize_tool_name

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from petasos.config.sections import PetasosConfig
    from petasos.enforce.core import Core
    from petasos.enforce.messages import TimedOut
    from petasos.enforce.types import ApprovalNotice, HostInfo, ToolCall

logger = logging.getLogger("petasos.enforce")

_PREFIX = "[BLOCKED by Petasos]"
_RULE_PREFIX = "petasos.guardrail."
_SESSION_CHOICES = frozenset({"session", "always"})
_ONCE_CHOICES = frozenset({"once"})
_DENIED_CHOICES = frozenset({"deny", "denied", "timeout", "cancelled", "canceled", "refused"})
# An answer about one of these covers one call. Another command may send another
# file, or the same one somewhere else.
_ONE_CALL_KINDS = frozenset({UNREAD_KIND, "upload"})
# What a session approval of each kind covers, as a person reads it.
_KIND_WORDS = MappingProxyType(
    {
        "settings": "single Petasos settings, including ones that loosen a check",
        "switch": "single settings that can switch off Petasos or one of its protections",
        "files": "whole settings files, which can switch Petasos off",
        "approvals": "which commands Hermes runs without asking",
        "plugin": "whether Petasos is on, how it is loaded, and its files",
        "profile": "which Hermes profile or home is used",
        "restart": "restarting or updating Hermes",
        "package": "what is installed for Petasos and its scanners",
        "record": "the Petasos event record",
        "whole": "a whole Hermes home, with its settings, its plugins and its event record",
    }
)
# How much of a target a person is shown, and how much of that is its end.
_SHOWN_MAX = 160
_SHOWN_END = 100
_MAX_BUMP = 8
_MAX_ASKED = 16
_MAX_ASKING_SESSIONS = 10_000


@dataclass(frozen=True, slots=True)
class Ruling:
    """What to do with one guardrail change.

    ``decision`` is the guardrail floor. ``None`` means a live session grant
    covers the change and the rest of the ladder still runs. ``until`` is the
    wall-clock second the grant lasts until.
    """

    decision: Decision | None
    name: str
    until: float | None = None
    kind: str = ""
    target: str = ""
    redaction: str = "unchanged"


class Grants:
    """Session grants for guardrail changes. One enforcer, its own clock.

    A generation number is never handed out twice, in any session, so nothing
    has to be remembered about a session that has no open ask and no live grant.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # By session and kind of change.
        self._until: dict[tuple[str, str], tuple[float, float]] = {}
        self._next = 1
        # The kinds each open ask showed.
        self._asked: dict[str, dict[int, tuple[str, ...]]] = {}

    def issue(
        self, session_id: str, kinds: tuple[str, ...], blocked: Callable[[str], bool]
    ) -> str | None:
        """A key Hermes will not auto-approve, or ``None`` when every try would."""
        with self._lock:
            for _ in range(_MAX_BUMP):
                generation = self._next
                self._next += 1
                key = _rule_key(generation, session_id)
                try:
                    auto = blocked(key)
                except Exception:
                    auto = True
                if not auto:
                    # The session that asked last is the last to be dropped.
                    asked = self._asked.pop(session_id, {})
                    self._asked[session_id] = asked
                    if len(self._asked) > _MAX_ASKING_SESSIONS:
                        # An answer to a dropped ask starts no grant, so the
                        # next change asks again.
                        del self._asked[next(iter(self._asked))]
                    if len(asked) >= _MAX_ASKED:
                        del asked[min(asked)]
                    asked[generation] = kinds
                    return key
            return None

    def claim(self, session_id: str, generation: int) -> tuple[str, ...]:
        """The kinds of change that were asked about, once for each key issued here.

        An answer for a key that was never issued here, or was already
        answered, gives none and starts nothing.
        """
        with self._lock:
            asked = self._asked.get(session_id)
            if asked is None or generation not in asked:
                return ()
            kinds = asked.pop(generation)
            if not asked:
                del self._asked[session_id]
            return kinds

    def asked(self, session_id: str, generation: int) -> tuple[str, ...]:
        """The kinds of change an open ask is about."""
        with self._lock:
            return self._asked.get(session_id, {}).get(generation, ())

    def accept(
        self, session_id: str, kind: str, now: float, seconds: float, until_wall: float
    ) -> None:
        """Remember a session grant for ``seconds`` from ``now`` on the enforcer clock.

        Grants that have run out are dropped here.
        """
        with self._lock:
            self._until = {name: row for name, row in self._until.items() if now < row[0]}
            self._until[session_id, kind] = (now + seconds, until_wall)

    def live(self, session_id: str, kind: str, now: float) -> float | None:
        """The wall time a live grant lasts until, or ``None``."""
        with self._lock:
            row = self._until.get((session_id, kind))
            if row is None or now >= row[0]:
                return None
            return row[1]

    def any_live(self, now: float) -> bool:
        """True when any session still has a grant."""
        with self._lock:
            return any(now < mono for mono, _wall in self._until.values())


def needs_own_yes(rule_key: str) -> bool:
    """Whether only a yes to Petasos's own question counts: a guardrail change or an upload."""
    return rule_key.startswith((_RULE_PREFIX, f"{UPLOAD_RULE}."))


def covered_since(core: Core, rule_key: str) -> bool:
    """Whether session answers given after this question cover all it asked about."""
    parsed = parse_rule_key(rule_key)
    if parsed is None:
        return False
    generation, session_id = parsed
    kinds, now = core.grants.asked(session_id, generation), core.clock.monotonic()
    return bool(kinds) and all(core.grants.live(session_id, kind, now) for kind in kinds)


def parse_rule_key(key: str) -> tuple[int, str] | None:
    """``(generation, session)`` from a guardrail rule key, or ``None``."""
    text = key.removeprefix("plugin_rule:")
    if not text.startswith(_RULE_PREFIX):
        return None
    rest = text[len(_RULE_PREFIX) :]
    generation, sep, session_id = rest.partition(".")
    if not sep or not generation.isdigit() or not session_id:
        return None
    return int(generation), session_id


def host_asks_person(host: HostInfo, call: ToolCall) -> bool:
    """A simple approval-policy command that the host will freshly ask about.

    This is only a host fact; ``ruling_for`` still owns the self-change mode.
    Shell syntax we cannot prove simple keeps the ask here.
    """
    if canonicalize_tool_name(call.tool) != "terminal":
        return False
    command = call.args.get("command")
    if not isinstance(command, str) or not command.strip():
        return False
    quote = ""
    escaped = False
    for char in command:
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote != "'":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            elif quote == '"' and char in "$`":
                return False
        elif char in "\"'":
            quote = char
        elif char in ";|&()`<>$\n\r{}":
            return False
    try:
        if not shlex.split(command):
            return False
        return (
            host.approval_policy_command(command) is True
            and host.command_judge(command) is CommandJudge.PERSON
        )
    except Exception:
        return False


def hidden_by(host: HostInfo) -> str:
    """Whose question could be shown instead of Petasos's. Any doubt names a plugin."""
    try:
        name = host.question_hidden_by()
    except Exception:
        return ANOTHER_PLUGIN
    return name if isinstance(name, str) else ANOTHER_PLUGIN


def _person_judges(host: HostInfo, call: ToolCall) -> bool:
    command = call.args.get("command")
    try:
        return (
            canonicalize_tool_name(call.tool) == "terminal"
            and isinstance(command, str)
            and host.command_judge(command) is CommandJudge.PERSON
        )
    except Exception:
        return False


def ruling_for(
    core: Core,
    call: ToolCall,
    session_id: str,
    *,
    kind: str,
    target: str,
    sent: bool = False,
    also: tuple[tuple[str, str], ...] = (),
) -> Ruling:
    """Decide one recognised change. Emits the decision event except a covered one.

    ``sent`` is a file that only leaves the machine, in a call that changes nothing.
    Hermes's own question to a person is then the one question; its guardian's
    judgment never is. ``also`` holds the kind and the target of each other change the
    call makes. The call is covered only when every one of them is, and one question
    asks about all that are not. A covered change is emitted by the caller after
    combining both policies.

    With nobody there the call is refused before any of that, an upload like a change,
    and also when a person allowed that kind earlier: a session answer covers only
    turns a person is present in.
    """
    shown, redaction = _shown(core, target)
    mode = _mode(core)
    if mode == "never":
        _emit(
            core,
            call,
            session_id,
            name="refused",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
        logger.info(
            "PETASOS_GUARDRAIL decision=refused tool=%s session=%s kind=%s",
            call.tool,
            session_id,
            kind,
        )
        return Ruling(
            Block(refused_message(call.tool, kind)),
            "refused",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
    now = core.clock.monotonic()
    changes = ((kind, target), *also)
    nobody = _nobody_there(core)
    if nobody or _cannot_ask(core):
        earlier = nobody and all(
            core.grants.live(session_id, name, now) is not None for name, _target in changes
        )
        _emit(
            core,
            call,
            session_id,
            name="unattended",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
        logger.info(
            "PETASOS_GUARDRAIL decision=unattended tool=%s session=%s kind=%s",
            call.tool,
            session_id,
            kind,
        )
        return Ruling(
            Block(_unattended(call.tool, kind, earlier=earlier)),
            "unattended",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
    if host_asks_person(core.host, call) or (sent and _person_judges(core.host, call)):
        return Ruling(None, "deferred", kind=kind, target=shown, redaction=redaction)
    lasting: list[float] = []
    asking: list[tuple[str, str]] = []
    for change in changes:
        until = core.grants.live(session_id, change[0], now)
        if until is None:
            asking.append(change)
        else:
            lasting.append(until)
    if not asking:
        return Ruling(
            None, "covered", until=min(lasting), kind=kind, target=shown, redaction=redaction
        )
    kinds = tuple(dict.fromkeys(name for name, _target in asking))
    kind = kinds[0]
    texts = [_shown(core, text) for _name, text in asking]
    shown = "; ".join(text for text, _redaction in texts)
    redaction = next((state for _text, state in texts if state != "unchanged"), "unchanged")
    ahead = hidden_by(core.host)
    if ahead:
        _emit(
            core,
            call,
            session_id,
            name="not_shown",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
        logger.info(
            "PETASOS_GUARDRAIL decision=not_shown tool=%s session=%s kind=%s",
            call.tool,
            session_id,
            kind,
        )
        return Ruling(
            Block(_not_shown(call, shown, kinds, ahead)),
            "not_shown",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
    key = core.grants.issue(session_id, kinds, lambda rule: _always(core, rule))
    if key is None:
        _emit(
            core,
            call,
            session_id,
            name="unattended",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
        logger.info(
            "PETASOS_GUARDRAIL decision=unattended tool=%s session=%s kind=%s",
            call.tool,
            session_id,
            kind,
        )
        return Ruling(
            Block(_unattended(call.tool, kind)),
            "unattended",
            kind=kind,
            target=shown,
            redaction=redaction,
        )
    _emit(
        core,
        call,
        session_id,
        name="held",
        kind=kind,
        target=shown,
        rule_id=key,
        redaction=redaction,
    )
    logger.info(
        "PETASOS_GUARDRAIL decision=held tool=%s session=%s rule_key=%s",
        call.tool,
        session_id,
        key,
    )
    return Ruling(
        Approve(_ask(call.tool, shown, kinds), key),
        "held",
        kind=kind,
        target=shown,
        redaction=redaction,
    )


def note_covered(core: Core, call: ToolCall, session_id: str, ruling: Ruling) -> None:
    """Record a live session grant or a fresh host-owned prompt."""
    if ruling.name == "deferred":
        _emit(
            core,
            call,
            session_id,
            name="deferred",
            kind=ruling.kind,
            target=ruling.target,
            redaction=ruling.redaction,
        )
        logger.info(
            "PETASOS_GUARDRAIL decision=deferred tool=%s session=%s; host will ask a person",
            call.tool,
            session_id,
        )
        return
    _emit(
        core,
        call,
        session_id,
        name="covered",
        kind=ruling.kind,
        target=ruling.target,
        until=ruling.until,
        scope="session",
        redaction=ruling.redaction,
    )
    logger.info(
        "PETASOS_GUARDRAIL decision=covered tool=%s session=%s until=%s",
        call.tool,
        session_id,
        "" if ruling.until is None else ruling.until,
    )


def note_blocked(core: Core, call: ToolCall, session_id: str, *, kind: str, target: str) -> None:
    """Record an attempt stopped by the content or session ladder."""
    shown, redaction = _shown(core, target)
    _emit(core, call, session_id, name="blocked", kind=kind, target=shown, redaction=redaction)


def note_answer(core: Core, notice: ApprovalNotice) -> None:
    """Remember a session answer, and record once, session, and denied."""
    if notice.decided_by not in {None, "human"}:
        return
    parsed = parse_rule_key(notice.pattern_key)
    if parsed is None:
        return
    generation, session_id = parsed
    kinds = core.grants.claim(session_id, generation)
    if not kinds:
        logger.info(
            "PETASOS_GUARDRAIL answer ignored session=%s generation=%s (not an open ask)",
            session_id,
            generation,
        )
        return
    choice = notice.choice.strip().lower() if isinstance(notice.choice, str) else ""
    # The ask this answers, so a reader can tie the two records together.
    asked = notice.pattern_key.removeprefix("plugin_rule:")
    kind = kinds[0]
    lasting = [name for name in kinds if name not in _ONE_CALL_KINDS]
    if choice in _SESSION_CHOICES and lasting:
        minutes = _minutes(core)
        now = core.clock.monotonic()
        wall = core.clock.time()
        until = wall + minutes * 60
        for kind in lasting:
            core.grants.accept(session_id, kind, now, minutes * 60, until)
            _emit(
                core,
                None,
                session_id,
                name="session",
                kind=kind,
                target="",
                until=until,
                scope="always" if choice == "always" else "session",
                rule_id=asked,
                tool="",
            )
        return
    if choice in _ONCE_CHOICES or choice in _SESSION_CHOICES:
        _emit(
            core,
            None,
            session_id,
            name="once",
            kind=kind,
            target="",
            # Kept when the person chose more than this kind can be given.
            scope=choice,
            rule_id=asked,
            tool="",
        )
        return
    if choice in _DENIED_CHOICES:
        _emit(
            core,
            None,
            session_id,
            name="denied",
            kind=kind,
            target="",
            scope=choice,
            rule_id=asked,
            tool="",
        )


def how_late(began: threading.Event) -> TimedOut:
    """Why a check ended without an answer. See ``AsyncBridge.run`` for ``began``."""
    return "out_of_time" if began.is_set() else "busy"


def hit_for(
    core: Core,
    call: ToolCall,
    session_id: str,
    also: list[GuardrailHit],
    *,
    until: float,
) -> GuardrailHit | CheckFailure | TimedOut | None:
    """Recognise a change when the guard did not run. Never raises.

    The first change of each other kind is added to ``also``. The whole check ends at
    ``until``, a time on ``time.monotonic``, the host's list of what it protects
    included. It runs on a loop where a caller does not wait for one that does not end.
    """
    if canonicalize_tool_name(call.tool) in _READ_ONLY_CANON:
        return None
    began = threading.Event()

    async def read() -> GuardrailHit | None:
        start_step()
        surface = core.host.guardrail_surface()
        if not isinstance(surface, GuardrailSurface):
            raise TypeError("guardrail surface is not a GuardrailSurface")
        start_step()
        protected = core.host.protected_paths()
        start_step()
        return recognize(
            call.tool if isinstance(call.tool, str) else "",
            call.args,
            protected=protected,
            surface=surface,
            also=also,
        )

    try:
        return core.runtime.run_reading(read, until, began)
    except TimeoutError:
        return how_late(began)
    except Exception as exc:
        failure = CheckFailure(f"{type(exc).__name__}: {exc}")
        core.check_failures.note(session_id, failure)
        return failure


def record_applied_settings(
    core: Core, before: PetasosConfig, *, before_armed: bool | None = None
) -> None:
    """Record the settings the enforcer just applied. Secret values are not included."""
    engine = core.engine
    if engine is None:
        return
    try:
        changed = _changed(to_mapping(before), to_mapping(engine.config))
        if before_armed is not None and before_armed != core.armed:
            changed["enabled"] = core.armed
    except Exception:
        logger.debug("settings-change diff failed", exc_info=True)
        return
    if not changed:
        return
    try:
        live = core.grants.any_live(core.clock.monotonic())
    except Exception:
        live = False
    paths = tuple(changed)
    _emit_raw(
        core,
        {
            "event_type": "settings_changed",
            "armed": core.armed,
            "session_id": "",
            "tool": "",
            "rule_id": None,
            "severity": None,
            "tier": None,
            "reason": _settings_reason(paths, live),
            "direction": "tool_call",
            "param_scan_degraded": False,
            "bypassed_count": None,
            "credential_redaction": "unchanged",
            "paths": list(paths),
            "values": {path: changed[path] for path in paths},
            "approval_live": live,
        },
    )


def _rule_key(generation: int, session_id: str) -> str:
    return f"{_RULE_PREFIX}{generation}.{session_id}"


def _mode(core: Core) -> str:
    engine = core.engine
    if engine is None:
        return "never"
    try:
        mode = engine.config.tools.self_change
    except Exception:
        return "never"
    return mode if mode == "approve" else "never"


def _minutes(core: Core) -> int:
    engine = core.engine
    if engine is None:
        return 30
    try:
        minutes = engine.config.tools.self_change_minutes
    except Exception:
        return 30
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 1:
        return 30
    return minutes


def _cannot_ask(core: Core) -> bool:
    if not core.host.approve_directive:
        return True
    # Only an explicit False is a person attached. Any other answer is not.
    try:
        return core.host.approval_grant().unattended is not False
    except Exception:
        return True


def _nobody_there(core: Core) -> bool:
    try:
        return core.host.approval_grant().nobody is not False
    except Exception:
        return True


def _always(core: Core, rule_key: str) -> bool:
    # A key is handed out only on an explicit False. Any other answer may be
    # a rule the host grants without asking.
    try:
        return core.host.rule_always_approved(rule_key) is not False
    except Exception:
        return True


def _shown(core: Core, target: str) -> tuple[str, str]:
    """The target as it may be displayed, and what redaction did to it.

    A long one is cut in the middle: a path ends in the name of its file.
    """
    try:
        text = core.host.display_path(target)
    except Exception:
        text = target
    if not isinstance(text, str):
        text = target
    shown, status = redact_display_text(text, MAX_PARAM_TEXT_LEN, redact=core.host.redactor)
    if len(shown) > _SHOWN_MAX:
        shown = f"{shown[: _SHOWN_MAX - _SHOWN_END - 1]}…{shown[-_SHOWN_END:]}"
    return shown, status


def refused_message(tool: str, kind: str = "") -> str:
    """The refusal for a guardrail change, or an unread command, the agent may not run."""
    if kind == UNREAD_KIND:
        return (
            f"{_PREFIX} Tool '{tool}' was NOT executed. "
            "Petasos could not read part of this command, and these settings do not let "
            "the agent run one like that. Write the command out in full."
        )
    return (
        f"{_PREFIX} Tool '{tool}' was NOT executed. "
        "Changing Petasos or Hermes guardrails from the agent was refused. "
        "The operator makes those changes from outside the agent."
    )


def not_asked_message(tool: str) -> str:
    """The refusal when nobody said yes to Petasos's own question about a call that needs it."""
    return (
        f"{_PREFIX} Tool '{tool}' was NOT executed. "
        "It may change Petasos or Hermes guardrails, or send a key or credential file to another "
        "machine, and a person has to say yes to Petasos's own question about that. Nobody did, "
        "usually because another plugin asked first. The person can do it outside the agent, in "
        "their own terminal."
    )


def _unattended(tool: str, kind: str, *, earlier: bool = False) -> str:
    if kind == "upload":
        return (
            f"{_PREFIX} Tool '{tool}' was NOT executed. "
            "Sending a file of Hermes or Petasos to another machine needs a person to "
            "approve it, and nobody can be asked. The command was refused."
        )
    if kind == UNREAD_KIND:
        return (
            f"{_PREFIX} Tool '{tool}' was NOT executed. "
            "Petasos could not read part of this command, so a person must approve it, "
            "and nobody can be asked. Write the command out in full."
        )
    if earlier:
        return (
            f"{_PREFIX} Tool '{tool}' was NOT executed. "
            "A person approved this kind of change to Petasos or Hermes guardrails earlier, "
            "but nobody is present now. The change was refused."
        )
    return (
        f"{_PREFIX} Tool '{tool}' was NOT executed. "
        "Changing Petasos or Hermes guardrails needs a person to approve it, "
        "and nobody can be asked. The change was refused."
    )


def _not_shown(call: ToolCall, target: str, kinds: tuple[str, ...], ahead: str) -> str:
    """The refusal when another plugin's question could hide Petasos's own."""
    runs = any(isinstance(call.args.get(name), str) for name in ("command", "code"))
    if kinds == ("upload",):
        what = "This would send a file of Hermes or Petasos to another machine"
        how = f"The person can send it from their own terminal. File: {target}."
    elif kinds == (UNREAD_KIND,):
        what = "Petasos could not read part of this command"
        how = "Write the command out in full, or let the person run it in their own terminal."
    elif runs:
        what = "This would change Petasos or Hermes guardrails"
        how = f"The person can run the command in their own terminal. It changes: {target}."
    else:
        what = "This would change Petasos or Hermes guardrails"
        how = (
            f"The person can change it outside the agent. File: {target}. For one Petasos "
            "setting they can run `hermes petasos config set` in their own terminal."
        )
    return f"{_PREFIX} Tool '{call.tool}' was NOT executed. {what}, {not_shown(ahead)} {how}"


def _ask(tool: str, target: str, kinds: tuple[str, ...]) -> str:
    changes = [kind for kind in kinds if kind not in _ONE_CALL_KINDS]
    if kinds == ("upload",):
        return (
            f"Petasos asks for approval before '{tool}' sends a file of Hermes or Petasos to "
            f"another machine. Target: {target}. {ONE_CALL}"
        )
    if not changes:
        return (
            "Petasos could not read part of this command, so it is asking before it runs. "
            f"Tool: '{tool}'. Reason: {target}. {ONE_CALL}"
        )
    what = "; ".join(_KIND_WORDS[kind] for kind in changes if kind in _KIND_WORDS)
    covers = f": {what}" if what else ""
    these = "this kind" if len(changes) == 1 else "these kinds"
    once = {
        "upload": " It also sends a file of Hermes or Petasos to another machine.",
        UNREAD_KIND: " Petasos could not read the rest of this command.",
    }
    rest = "".join(said for kind, said in once.items() if kind in kinds)
    rest += " That part is allowed for this one call." if rest else ""
    return (
        f"Petasos asks for approval before changing guardrails with '{tool}'. "
        f"Target: {target}. "
        f"A session approval covers later changes of {these} in this conversation, "
        f"until it expires{covers}.{rest}"
    )


def _emit(
    core: Core,
    call: ToolCall | None,
    session_id: str,
    *,
    name: str,
    kind: str,
    target: str,
    until: float | None = None,
    scope: str | None = None,
    rule_id: str | None = None,
    tool: str | None = None,
    redaction: str = "unchanged",
) -> None:
    _emit_raw(
        core,
        {
            "event_type": "guardrail",
            "decision": name,
            "kind": kind,
            "target": target,
            "until": until,
            "scope": scope,
            "armed": core.armed,
            "session_id": session_id,
            "tool": call.tool if tool is None and call is not None else (tool or ""),
            "rule_id": rule_id,
            "severity": _severity(name),
            "tier": None,
            "reason": _reason(name, kind, target, until, scope),
            "direction": "tool_call",
            "param_scan_degraded": False,
            "bypassed_count": None,
            "credential_redaction": redaction,
            **_call_ids(call),
        },
    )


def _call_ids(call: ToolCall | None) -> dict[str, str]:
    """The host's ids for the call, when it supplied them."""
    ids: dict[str, str] = {}
    for name in ("tool_call_id", "turn_id"):
        value = getattr(call, name, None)
        if isinstance(value, str) and value:
            ids[name] = value
    return ids


def _severity(name: str) -> str | None:
    if name in {"refused", "unattended", "not_shown", "held", "covered", "blocked", "deferred"}:
        return "critical"
    return None


def _reason(name: str, kind: str, target: str, until: float | None, scope: str | None) -> str:
    if name == "blocked":
        what = "unread command" if kind == UNREAD_KIND else "guardrail change"
        return f"{what} stopped by content or session policy ({kind}): {target}".strip()
    if name == "refused":
        return f"guardrail refused ({kind}): {target}".strip()
    if name == "unattended":
        return f"guardrail unattended ({kind}): {target}".strip()
    if name == "not_shown":
        return f"guardrail question could be hidden by another plugin's ({kind}): {target}".strip()
    if name == "held":
        return f"guardrail held ({kind}): {target}".strip()
    if name == "deferred":
        return f"guardrail left to host to ask a person ({kind}): {target}".strip()
    if name == "covered":
        return f"guardrail covered until {until} ({kind}): {target}".strip()
    if name == "session":
        return f"guardrail session until {until} scope={scope}"
    if name == "once":
        return "guardrail once"
    if name == "denied":
        return f"guardrail denied scope={scope}"
    return f"guardrail {name}"


def _settings_reason(paths: tuple[str, ...], live: bool) -> str:
    listed = ", ".join(paths)
    if live:
        return f"settings changed: {listed}; a session approval was live"
    return f"settings changed: {listed}; no session approval was live"


def _emit_raw(core: Core, event: dict[str, Any]) -> None:
    sink = core._sink
    if sink is None:
        return
    try:
        sink.emit(event)
    except Exception:
        logger.debug("guardrail event failed", exc_info=True)


def _changed(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, object]:
    left = _flatten(before)
    right = _flatten(after)
    changed: dict[str, object] = {}
    for path in sorted(set(left) | set(right)):
        if left.get(path) != right.get(path):
            changed[path] = right.get(path)
    return changed


def _flatten(node: Mapping[str, Any], prefix: str = "") -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in node.items():
        if not isinstance(key, str):
            continue
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            found.update(_flatten(value, path))
        else:
            found[path] = value
    return found
