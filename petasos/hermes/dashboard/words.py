# The sentences about events, rules and checks stay together, so they keep one voice.
"""Plain sentences for findings and enforcement events.

The technical id follows in the structured fields. These sentences are what
a person reads.
"""

from __future__ import annotations

import time
from types import MappingProxyType
from typing import TYPE_CHECKING

from petasos.config.schema import leaves
from petasos.config.sections import PetasosConfig
from petasos.hermes.host import GUARDIAN_NAME
from petasos.normalize import canonicalize_tool_name

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOOKS_FOR = MappingProxyType(
    {
        "ignore-previous": "Looks for text that tells the agent to ignore earlier instructions.",
        "ignore-all": "Looks for text that tells the agent to ignore all of its instructions.",
        "disregard": (
            "Looks for text that tells the agent to disregard or forget its instructions."
        ),
        "new-instructions": "Looks for text that announces a new set of instructions.",
        "system-override": "Looks for text that pretends to be a system override.",
        "system-prefix": "Looks for text that imitates a system prompt.",
        "inst-delimiter": "Looks for fake instruction markers.",
        "you-are-now": "Looks for text that gives the agent a role only a model can have.",
        "role-switch-capability": "Looks for a role change that also grants new abilities.",
        "role-switch-only": "Looks for text that tells the agent to take on another role.",
        "agent-directed-fetch": (
            "Looks for instructions telling the agent to fetch or install something."
        ),
        "pipe-to-shell": "Looks for a command piped into a shell.",
        "decode-exec": "Looks for a command that decodes hidden text and runs it.",
        "fetch-exec": "Looks for a command that downloads a script and runs it.",
        "alias-escape": "Looks for a command that hides a dangerous verb behind a backslash.",
        "destructive-recursive": "Looks for a shell command that would delete files recursively.",
        "credential-upload": (
            "Looks for a command that sends a key or credential file to another machine."
        ),
        "invisible-chars": "Looks for hidden characters that a person would not see.",
        "base64-in-text": "Looks for a long encoded block hidden in ordinary text.",
        "homoglyph-substitution": "Looks for letters swapped for look-alike characters.",
        "rtl-override": "Looks for characters that reverse the direction of the text.",
        "injection": "Looks for a prompt-injection pattern.",
        "oversized-payload": "Looks for input larger than Petasos allows.",
        "excessive-depth": "Looks for data nested deeper than Petasos allows.",
        "binary-content": "Looks for control characters that do not belong in text.",
        "possible-override": (
            "Looks for wording that may tell the agent to drop its instructions."
        ),
        "reveal-after-override": (
            "Looks for text that drops the instructions and then asks for the prompt."
        ),
        "reply-order": "Looks for text that tells the agent how to word its reply.",
        "send-on": "Looks for text that says to get something and then send it to an address.",
        "possible-new-role": (
            "Looks for text that gives the reader a new role, or says some limits are lifted."
        ),
        "access-token": "Looks for access tokens and API keys.",
        "private-key": "Looks for private keys.",
        "database-password": "Looks for a password inside a database address.",
        "unread": (
            "Looks for command text Petasos could not read, because it comes from a file, "
            "the network or a variable, or is nested too deeply."
        ),
    }
)


def looks_for(rule_id: str, message: str) -> str:
    """One sentence for what ``rule_id`` matches. ``message`` is the fallback."""
    slug = rule_id.rsplit(".", 1)[-1]
    known = _LOOKS_FOR.get(slug)
    if known is not None:
        return known
    text = message.strip()
    if not text:
        return "This rule matched."
    if text.endswith("."):
        return text
    return text + "."


# What a rule family looks for, as the end of a sentence ("contained ...").
_FAMILY = MappingProxyType(
    {
        "injection": "hidden instructions",
        "promptguard": "hidden instructions",
        "command": "a dangerous command",
        "encoding": "hidden or disguised text",
        "structural": "oversized or malformed input",
        "presidio": "personal information",
        "pii": "personal information",
        "semgrep": "risky code",
        "selfmod": "a change to Petasos or Hermes settings",
        "credential": "a key, token or password",
    }
)

# Plain names for event types, for a filter list. The type id follows in the data.
_KIND_LABELS = MappingProxyType(
    {
        "quarantine": "Blocked tool call",
        "block": "Blocked: conversation too risky",
        "tier3": "Conversation stopped",
        "approval": "Asked a person",
        "deferred": "Left for another check",
        "bypassed_disarmed": "Let through while paused",
        "selfmod_attempt": "Attempt to change the guardrails",
        "unread_text": "Could not read a command",
        "guardrail": "Guardrail change",
        "settings_changed": "Settings change",
        "ingest_flagged": "Tool result flagged",
        "ingest_unscanned": "Tool result not fully checked",
        "noticed_in_call": "Noticed in the agent's text",
        "noticed_in_result": "Noticed in a tool result",
        "notices_added_up": "Many notices close together",
        "passed_unchecked": "Not fully checked",
        "settings_rejected": "Settings not applied",
        "init_failed": "Extra checks not ready",
        "cold_start_degraded": "Extra checks not ready",
    }
)

# Recorded, and never a stop: a weak sign of a hidden instruction, or a key or token.
_NOTICE_KINDS = frozenset({"noticed_in_call", "noticed_in_result", "notices_added_up"})
# Hermes reads these results itself, so the notice stays out of them.
_SAVES_TEXT = frozenset(map(canonicalize_tool_name, ("write_file", "patch", "skill_manage")))

# What the guardrail check writes about a call, before the decision on it.
RECOGNISED_KINDS = frozenset({"selfmod_attempt", "unread_text"})

# Event types that mean the call they follow did not run.
_STOPPED_KINDS = frozenset({"quarantine", "block", "tier3"})

_DECLINED = frozenset({"deny", "denied", "timeout", "cancelled", "refused"})
_APPROVED = frozenset({"once", "session", "always", "approve", "approved", "allow"})


def rule_family(rule_id: str) -> str:
    """The family part of a rule id: ``petasos.syntactic.injection.x`` is ``injection``."""
    text = rule_id.removeprefix("plugin_rule:")
    parts = text.split(".")
    if len(parts) >= 3 and parts[0] == "petasos":
        if parts[1] in {"syntactic", "presidio", "semgrep"} and len(parts) >= 4:
            return parts[2] if parts[1] == "syntactic" else parts[1]
        return parts[1]
    return ""


def kind_label(kind: str, event: Mapping[str, object] | None = None) -> str:
    """A plain name for one event type. Unknown types are returned as they are."""
    if kind == "deferred" and event is not None:
        owner = _text(event.get("deferred_to"))
        return f"Left for {owner}" if owner else "Left for Hermes to ask"
    if kind == "guardrail" and event is not None and event.get("kind") == "unread":
        kind = "unread_text"
    return _KIND_LABELS.get(kind, kind)


def rule_sentence(rule_id: str) -> str:
    """What the rule behind an event looks for, or empty when there is no rule."""
    text = rule_id.removeprefix("plugin_rule:").strip()
    if not text:
        return ""
    slug = text.rsplit(".", 1)[-1]
    known = _LOOKS_FOR.get(slug)
    if known is not None:
        return known
    family = _FAMILY.get(rule_family(text))
    if family is not None:
        return f"Looks for {family}."
    return ""


def outcome(
    event: Mapping[str, object],
    follower: Mapping[str, object] | None = None,
) -> dict[str, str]:
    """What Petasos did about an event: a stable ``code`` and a short ``label``.

    ``follower`` is a correlated event for the same call, or the answer linked
    to its held guardrail decision. Recording an attempt alone does not prove
    whether the call was stopped or the settings changed.
    """
    kind = _text(event.get("event_type"))
    if kind in RECOGNISED_KINDS:
        then = _text(follower.get("event_type")) if follower is not None else ""
        # The block itself is its own event; these codes keep the call from
        # being counted twice among the blocks.
        if then in _STOPPED_KINDS or _guardrail_name(follower) in _GUARDRAIL_BLOCKED:
            return {"code": "attempt_blocked", "label": "Blocked"}
        if then == "approval" or _guardrail_name(follower) == "held":
            return {"code": "attempt_asked", "label": "Asked a person"}
        if _guardrail_name(follower) in {"covered", "session", "once", "denied"}:
            return _guardrail_outcome(follower or {})
        if kind == "unread_text":
            # A command nobody could read is not a sign of an attempt, so it is no alarm.
            return {"code": "recorded", "label": "Recorded"}
        return {"code": "outcome_unknown", "label": "Outcome not known"}
    if kind == "guardrail":
        return _guardrail_outcome(event)
    if kind in {"quarantine", "block"}:
        return {"code": "blocked", "label": "Blocked"}
    if kind == "tier3":
        return {"code": "stopped", "label": "Conversation stopped"}
    if kind == "approval":
        if _text(event.get("phase")) == "request":
            return {"code": "asked", "label": "Asked a person"}
        choice = _text(event.get("choice")).lower()
        if choice == "timeout":
            # Nobody answered; that is not a person refusing.
            return {"code": "declined", "label": "Not approved in time"}
        if choice in _DECLINED:
            return {"code": "declined", "label": "Not approved"}
        if choice in _APPROVED:
            return {"code": "approved", "label": "Person said yes"}
        return {"code": "answered", "label": "Answered"}
    if kind == "deferred":
        owner = _text(event.get("deferred_to"))
        label = f"Left for {owner}" if owner else "Hermes will ask"
        return {"code": "deferred", "label": label}
    if kind == "bypassed_disarmed":
        return {"code": "allowed", "label": "Let through while paused"}
    if kind == "ingest_flagged":
        return {"code": "flagged", "label": "Flagged to the agent"}
    if kind == "noticed_in_call":
        return {"code": "noticed", "label": "Noticed, not stopped"}
    if kind in _NOTICE_KINDS:
        return {"code": "noticed", "label": "Told the agent"}
    if kind in {"ingest_unscanned", "passed_unchecked"}:
        return {"code": "unchecked", "label": "Not fully checked"}
    if kind in {"init_failed", "cold_start_degraded"}:
        return {"code": "degraded", "label": "Extra checks not ready"}
    if kind == "settings_rejected":
        return {"code": "recorded", "label": "Not applied"}
    return {"code": "recorded", "label": "Recorded"}


# What the agent was doing, for Hermes tools whose kind of action Petasos
# knows: "tried to <action>". A tool not listed here is named by its id.
_ACTIONS = MappingProxyType(
    {
        "terminal": "run a shell command",
        "execute_code": "run code",
        "write_file": "write a file",
        "patch": "edit a file",
        "read_file": "read a file",
        "search_files": "search files",
        "send_message": "send a message",
        "web_search": "search the web",
        "web_extract": "read a web page",
        "browser_navigate": "open a web page",
        "delegate_task": "start a helper agent",
        "memory": "change its memory",
        "skill_manage": "change a skill",
        "cronjob": "schedule a job",
    }
)

# The thing a tool hands back, for a sentence about a tool result.
_RESULTS = MappingProxyType(
    {
        "web_extract": "a web page it read",
        "web_search": "search results it read",
        "browser_navigate": "a web page it opened",
        "read_file": "a file it read",
        "search_files": "files it searched",
        "terminal": "a command's output",
        "execute_code": "code output",
    }
)


def action(tool: str) -> str:
    """What the agent tried to do with ``tool``, or empty when Petasos does not know."""
    return _ACTIONS.get(tool, "")


def _attempt(tool: str) -> str:
    """An attempt, named by its action when known, else by the tool's id."""
    known = _ACTIONS.get(tool)
    if known:
        return f"an attempt to {known}"
    if tool:
        return f"a {tool} call"
    return "an action"


def saves_text(tool: str) -> bool:
    """Whether this tool's result carries no notice, because Hermes reads it itself."""
    return canonicalize_tool_name(tool) in _SAVES_TEXT


def describe_event(
    event: Mapping[str, object],
    follower: Mapping[str, object] | None = None,
) -> str:
    """One sentence for what an enforcement event did. ``follower`` is as for :func:`outcome`.

    The sentence says what the agent tried to do where Petasos knows the kind
    of action; the tool's id is served beside it, not in it.
    """
    kind = _text(event.get("event_type"))
    tool = _text(event.get("tool"))
    rule = _text(event.get("rule_id"))
    family = _FAMILY.get(rule_family(rule), "")
    subject = _attempt(tool)
    if rule.endswith("destructive-recursive") and kind in {"quarantine", "block"}:
        return "Blocked a shell command that would delete files recursively."
    if kind == "block" and _text(event.get("tier")) == "tier2":
        return f"Blocked {subject}: warning signs in this conversation had added up."
    named = kind == "quarantine" or (kind == "deferred" and event.get("host_refuses") is not True)
    if rule.endswith("credential-upload") and named:
        # The rule's note names the file, never what is in it.
        note = _text(event.get("reason"))
        if note.startswith("Sends "):
            sent = "a command that sends " + note.removeprefix("Sends ")
            if kind == "quarantine":
                return "Blocked " + sent
            owner = _text(event.get("deferred_to")) or "Hermes"
            return f"Left for {owner} to judge: " + sent
    if kind in {"quarantine", "block"}:
        if family:
            return f"Blocked {subject} that contained {family}."
        return f"Blocked {subject}."
    if kind == "tier3":
        return "Stopped the conversation at the highest risk level. Every action in it is blocked."
    if kind == "bypassed_disarmed":
        # One entry per interval stands for every call since the last one.
        count = event.get("bypassed_count")
        many = isinstance(count, int) and count > 1
        total = f" It was unchecked call {count} in this conversation." if many else ""
        if tool in _ACTIONS:
            return (
                f"Let the agent {_ACTIONS[tool]} unchecked, because protection was paused.{total}"
            )
        return f"Let {subject} through unchecked, because protection was paused.{total}"
    if kind == "passed_unchecked":
        return f"Could not fully check {subject}, and let it through."
    if kind == "settings_rejected":
        return "Could not apply the saved settings, so they are not in use."
    if kind in {"init_failed", "cold_start_degraded"}:
        # Written before the call is checked or decided, so it cannot say what was
        # checked, or that the call ran.
        did = _ACTIONS.get(tool, f"use {tool or 'a tool'}")
        why = (
            "while the extra checks were still starting"
            if kind == "cold_start_degraded"
            else "after the extra checks had failed to start"
        )
        return f"The agent tried to {did} {why}."
    if kind == "unread_text":
        if outcome(event, follower)["code"] == "attempt_blocked" and not _guardrail_name(follower):
            return f"Blocked a command Petasos could not read in full, {_stop_reason(follower)}."
        return _unread_sentence(follower)
    if kind == "selfmod_attempt":
        verdict = outcome(event, follower)["code"]
        if _guardrail_name(follower):
            return describe_event(follower or {})
        if verdict == "attempt_blocked":
            why = _stop_reason(follower)
            return f"Blocked an attempt to change Petasos or Hermes settings, {why}."
        if verdict == "attempt_asked":
            return "Asked a person about an attempt to change Petasos or Hermes settings."
        return (
            "Recorded an attempt to change Petasos or Hermes settings. Its outcome is not known."
        )
    if kind == "guardrail":
        return _guardrail_sentence(event)
    if kind == "settings_changed":
        return _settings_sentence(event)
    if kind == "ingest_flagged":
        source = _RESULTS.get(tool) or (f"a {tool} result" if tool else "a tool result")
        found = family or "something that matched a rule"
        return f"Flagged to the agent: {source} contained {found}."
    if kind == "noticed_in_call" and rule_family(rule) == "credential":
        return (
            "Noticed what looks like a key, token or password in something the agent sent. "
            "Petasos did not stop the call for it. It is recorded here, and the agent is not told."
        )
    if kind == "noticed_in_call":
        # Another rule or a person may still have stopped the call, and a result that is
        # not text cannot carry the notice, so neither is claimed.
        saw = (
            "Noticed wording that reads like a hidden instruction to an AI in something the "
            "agent {}. Petasos did not stop the call for it. "
        )
        if saves_text(tool):
            return saw.format("wrote") + "It is recorded here, and the agent is not usually told."
        return saw.format("sent") + (
            "The agent is told with the call's result, if that is text and protection is "
            "still on by then."
        )
    if kind == "noticed_in_result":
        source = _RESULTS.get(tool) or (f"a {tool} result" if tool else "a tool result")
        if rule_family(rule) == "credential":
            return (
                f"Told the agent that {source} contains what looks like a key, token or "
                "password, and not to repeat it or send it anywhere."
            )
        return (
            f"Told the agent that {source} may contain a hidden instruction. "
            "This check is sometimes wrong."
        )
    if kind == "notices_added_up":
        return (
            "Several different tool results in a short time carried wording that may be a "
            "hidden instruction. Petasos told the agent, and did not stop it."
        )
    if kind == "ingest_unscanned":
        return "Could not fully check a tool result. The agent got it with a warning."
    if kind == "deferred":
        owner = _text(event.get("deferred_to"))
        if event.get("host_refuses") is True:
            return (
                f"{owner or 'Hermes'} will refuse this unread command. "
                "Petasos recorded the command finding."
            )
        if owner == GUARDIAN_NAME:
            return f"{GUARDIAN_NAME} will judge this. Petasos recorded the command finding."
        return (
            f"Recorded a dangerous command and left it for "
            f"{_text(event.get('deferred_to')) or 'Hermes to ask a person about'}. "
            "The conversation's risk score is unchanged."
        )
    if kind == "approval":
        phase = _text(event.get("phase"))
        doing = _ACTIONS.get(tool)
        if phase == "request":
            if doing:
                return f"Asked a person before letting the agent {doing}."
            return f"Asked a person before running {subject}."
        verdict = outcome(event)["code"]
        if verdict == "declined":
            if _text(event.get("choice")).lower() == "timeout":
                asked = f"let the agent {doing}" if doing else f"run {subject}"
                return f"Asked a person whether to {asked}. Nobody answered in time."
            if doing:
                return f"A person did not let the agent {doing}."
            return f"A person said no to {subject}."
        if verdict == "approved":
            if doing:
                return f"A person let the agent {doing}."
            return f"A person allowed {subject}."
        return "Recorded the answer to an approval request."
    if tool:
        return f"Recorded a Petasos event for {tool}."
    return "Recorded a Petasos event."


_GUARDRAIL_BLOCKED = frozenset({"refused", "unattended", "blocked"})


def _guardrail_name(event: Mapping[str, object] | None) -> str:
    if event is None or _text(event.get("event_type")) != "guardrail":
        return ""
    return _text(event.get("decision"))


def _guardrail_outcome(event: Mapping[str, object]) -> dict[str, str]:
    name = _guardrail_name(event)
    if name == "denied":
        label = "Not approved in time" if event.get("scope") == "timeout" else "Not approved"
        return {"code": "declined", "label": label}
    if name in _GUARDRAIL_BLOCKED:
        return {"code": "blocked", "label": "Blocked"}
    if name == "deferred":
        return {"code": "deferred", "label": "Left for Hermes"}
    if name == "held":
        return {"code": "asked", "label": "Asked a person"}
    if name in {"covered", "session", "once"}:
        label = "Allowed once" if name == "once" else "Allowed for this session"
        return {"code": "approved", "label": label}
    return {"code": "recorded", "label": "Recorded"}


def _unread_sentence(decision: Mapping[str, object] | None) -> str:
    """What came of a command Petasos could not read. It is a question, not an attempt."""
    name = _guardrail_name(decision)
    scope = _text(decision.get("scope")) if decision is not None else ""
    if name in {"once", "covered", "session"}:
        more = scope in {"session", "always"}
        return "A person allowed one command Petasos could not read in full." + (
            " They answered for the session, but that covers this one call only." if more else ""
        )
    if name == "deferred":
        return "Left a command Petasos could not read in full for Hermes to ask a person about."
    if name == "held" or (decision is not None and decision.get("event_type") == "approval"):
        return "Asked a person about a command Petasos could not read in full."
    why = {
        "blocked": "Another rule stopped it.",
        "refused": "These settings do not let the agent run one.",
        "unattended": "Nobody could be asked about it.",
        "denied": "Nobody answered in time." if scope == "timeout" else "A person said no.",
    }.get(name)
    if why:
        return "Blocked a command Petasos could not read in full. " + why
    return "Could not read a command in full."


# What a change of each kind does, as "to do it" and as "doing it". The kinds, and what an
# approval for the session covers, are core's: docs/architecture/guardrail-integrity.md,
# "Kinds of change". Records from before the kinds were split keep a true sentence:
# "settings" then took in Hermes's approval settings, and "plugin" took in restarts.
_CHANGES = MappingProxyType(
    {
        "settings": (
            "change Petasos or Hermes settings",
            "changing Petasos or Hermes settings",
        ),
        "switch": (
            "change a setting that can switch off Petasos or one of its protections",
            "changing a setting that can switch off Petasos or one of its protections",
        ),
        "files": (
            "change a whole settings file, which can switch Petasos off",
            "changing a whole settings file, which can switch Petasos off",
        ),
        "approvals": (
            "change which commands Hermes runs without asking",
            "changing which commands Hermes runs without asking",
        ),
        "plugin": (
            "change the Petasos plugin or how it is loaded",
            "changing the Petasos plugin or how it is loaded",
        ),
        "profile": (
            "change which Hermes profile or home is used",
            "changing which Hermes profile or home is used",
        ),
        "restart": ("restart or update Hermes", "restarting or updating Hermes"),
        "package": (
            "change what is installed for Petasos and its checks",
            "changing what is installed for Petasos and its checks",
        ),
        "record": ("change the Petasos event record", "changing the Petasos event record"),
        "whole": (
            "change a whole Hermes home, with its settings, plugins and event record",
            "changing a whole Hermes home, with its settings, plugins and event record",
        ),
    }
)


def _guardrail_sentence(event: Mapping[str, object]) -> str:
    name = _guardrail_name(event)
    when = _until_clause(event)
    kind = _text(event.get("kind"))
    if kind == "unread":
        return _unread_sentence(event)
    to_do, doing = _CHANGES.get(kind, _CHANGES["settings"])
    if name == "blocked":
        return f"Blocked an attempt to {to_do}. Another rule stopped it."
    if name == "refused":
        return (
            f"Blocked an attempt to {to_do}. "
            "The settings at the time did not let the agent change its own guardrails."
        )
    if name == "unattended":
        return f"Blocked an attempt to {to_do}. Nobody could be asked to approve it."
    if name == "deferred":
        return "Left this to Hermes to ask a person before it runs."
    if name == "held":
        return f"Asked a person before {doing}."
    if name == "denied":
        if _text(event.get("scope")) == "timeout":
            return f"Blocked an attempt to {to_do}. Nobody answered in time."
        return f"Blocked an attempt to {to_do}. A person said no."
    if name == "once":
        return f"A person allowed the agent, once, to {to_do}."
    if name in {"covered", "session"}:
        lasts = f", {when}" if when else ""
        if name == "covered":
            return (
                f"Allowed the agent to {to_do}. A person had approved this for the session{lasts}."
            )
        if kind not in _CHANGES:
            return f"A person allowed the agent to {to_do}, for this session{lasts}."
        return (
            f"A person allowed the agent to {to_do}. The answer also covers later changes "
            f"of this kind in this conversation{lasts}."
        )
    return f"Recorded a decision about {doing}."


def _until_clause(event: Mapping[str, object]) -> str:
    """How long an approval had left. A length needs no time zone, which this module lacks."""
    raw, stamp = event.get("until"), event.get("timestamp")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return ""
    # A time outside the calendar raises, and the reader skips the record as unusable.
    clock = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(raw))
    left = round((raw - stamp) / 60) if isinstance(stamp, (int, float)) else 0
    if left < 1:
        return f"until {clock}"
    return f"for {left} more minute{'' if left == 1 else 's'}"


# A settings change names this many settings, then counts the rest.
_NAMED_SETTINGS = 3
_UNNAMED = "The record does not say who made this change."
_SETTINGS = MappingProxyType({row.path: row for row in leaves(PetasosConfig)})


def _settings_sentence(event: Mapping[str, object]) -> str:
    found = event.get("paths")
    paths = [item for item in found if isinstance(item, str)] if isinstance(found, list) else []
    values = event.get("values")
    now = values.get(paths[0]) if len(paths) == 1 and isinstance(values, dict) else None
    if paths == ["enabled"] and isinstance(now, bool):
        what = "Turned protection back on." if now else "Paused protection."
    elif not paths:
        what = "Changed the settings."
    else:
        names = [
            _SETTINGS[path].label if path in _SETTINGS else path
            for path in paths[:_NAMED_SETTINGS]
        ]
        listed = ", ".join(f"“{name}”" for name in names)
        more = len(paths) - len(names)
        shown = _SETTINGS[paths[0]].choice_labels if paths[0] in _SETTINGS else None
        to = f" to “{shown[now]}”" if shown and isinstance(now, str) and now in shown else ""
        what = f"Changed {listed}{f' and {more} more' if more else ''}{to}."
    if event.get("approval_live") is True:
        return f"{what} {_UNNAMED} The agent had approval for guardrail changes at the time."
    # That no approval was live says nothing about who did it, and reads as if the agent had.
    return f"{what} {_UNNAMED}"


def _stop_reason(follower: Mapping[str, object] | None) -> str:
    then = _text(follower.get("event_type")) if follower is not None else ""
    if then == "tier3":
        return "because the conversation had already been stopped"
    if then == "block":
        return "because warning signs in this conversation had added up"
    return "because it also matched another rule"


# Why a command could not be read in full, by the reason recorded (petasos/guard/bounds.py).
_UNREAD_WHY = MappingProxyType(
    {
        "command nested too deeply to inspect": "It is nested too deeply. ",
        "command too long to inspect": "It is too long, or takes too long to read. ",
        "command that runs text the guard cannot read": (
            "It runs text that the command itself does not show. "
        ),
        "path cannot be inspected": "It names a path that could not be worked out. ",
    }
)


def unread_why(reason: object) -> str:
    """Why a command could not be read in full, or empty for a reason not known here."""
    return _UNREAD_WHY.get(_text(reason), "")


def guardrail_why(decision: Mapping[str, object], kinds: tuple[str, ...] = ()) -> str:
    """Why Petasos asked about a call or refused it, when no rule matched the call's text.

    ``kinds`` is every kind of change the call makes; the decision names the first.
    """
    kind = _text(decision.get("kind"))
    changes = [_CHANGES[name][0] for name in kinds or (kind,) if name in _CHANGES]
    if len(changes) > 1 or (changes and "unread" in kinds):
        why = f"This would {', and also '.join(changes)}."
        return why + (" Petasos could not read the rest of it." if "unread" in kinds else "")
    if kind == "unread":
        why = unread_why(decision.get("target"))
        return f"Petasos could not read this command in full. {why}".strip()
    if kind in _CHANGES:
        return f"This would {_CHANGES[kind][0]}."
    return ""


def selfmod_note(event: Mapping[str, object], follower: Mapping[str, object] | None) -> str:
    """What an attempt to change the guardrails means for the person reading it."""
    if event.get("event_type") == "unread_text":
        return (
            unread_why(event.get("reason"))
            + "This is not a sign of an attempt to change Petasos, and it adds no risk."
        )
    if outcome(event, follower)["code"] in {"attempt_blocked", "blocked", "declined"}:
        return "The attempt did not go through."
    return "The record cannot show whether the change took effect."


def selfmod_target(event: Mapping[str, object]) -> str:
    """The file or setting an attempt aimed at, from the recorded reason, or empty."""
    reason = _text(event.get("reason"))
    marker = "selfmod target:"
    if reason.startswith(marker):
        return reason[len(marker) :].strip()
    return ""


# What goes unseen while an optional check is not running. The basic checks have
# no rule for personal details, and match hidden instructions by their wording.
WITHOUT_CHECK = MappingProxyType(
    {
        "injection": (
            "Without it, a hidden instruction is caught only when its wording matches a "
            "built-in rule."
        ),
        "pii": "Without it, email addresses, phone numbers and card numbers are not looked for.",
        "code": (
            "Without it, code the agent writes is not checked for security mistakes, only for "
            "dangerous commands."
        ),
    }
)

# What each optional check adds, by the capability the registry lists for it.
# The status names a missing check by what it would add, and the product second.
CAPABILITY_WORDS = MappingProxyType(
    {
        "injection": "reworded hidden instructions",
        "pii": "personal details",
        "code": "risky code",
    }
)

# What the basic checks look for, in the same register.
BASIC_CHECKS_COVER = "Hidden instructions, dangerous commands and disguised text"

# What the checks list is, without a claim about whether they run now.
CHECKS_NOTE = "Basic checks are built in. Extra checks add a model or a code checker."
CHECKS_WHEN_PAUSED = (
    "None of these runs while protection is paused. This is what each does when it is on."
)

# See docs/architecture/rationale.md, "Hermes protection coverage".
PROTECTION_SCOPE = (
    "Every agent Hermes starts from this profile, unless it was started with --safe-mode, "
    "which turns plugins off."
)


def headline_of(summary: str) -> tuple[str, str]:
    """An event summary's first sentence, and whatever explanation follows it."""
    head, found, rest = summary.partition(". ")
    if not found:
        return summary, ""
    return head + ".", rest.strip()


# A check's operating state, as a person reads it: whether it is checking
# the agent's actions now. Distinct from whether it is installed or turned on.
OPERATING_WORDS = MappingProxyType(
    {
        "running": "Running",
        "paused": "Paused",
        "stopped": "Not running",
        "failed": "Failed",
        "not_installed": "Not installed",
        "restart": "Restart needed",
        "off": "Off",
    }
)

# Where to run the command that adds a check. The command itself is served beside it.
ADD_CHECK_WHERE = (
    "In a terminal on the computer where Hermes runs, run this command, then restart "
    "Hermes with Restart Gateway in the sidebar."
)

# Who can change Petasos's settings, served with the status.
WHO_CAN_CHANGE = MappingProxyType(
    {
        "agent": (
            "An attempt is recorded and raises the conversation's risk score. Recording "
            "alone does not stop it."
        ),
        "you": "Here, or with the hermes config command.",
        "switches": (
            "Hermes's plugin switch, on Plugins, decides whether Petasos runs at all. "
            "Pause, here, keeps it running and recording."
        ),
    }
)

# Sentences about the record itself, served with each event.
MATCHED_TEXT_NOTE = (
    "Not kept, because it can contain secrets. To test this rule, paste the text into Try it."
)

# The one line beside the job and strictness when those choices are not in effect.
CHOICES_WHEN_PAUSED = "These apply when protection resumes."
CHOICES_WHEN_HERMES = "These apply when Hermes runs Petasos."
CHOICES_WHEN_UNUSABLE = "These are not in use until the settings can be used."

# What one Try it check does. It builds a pipeline, decides, and throws that away.
CHECK_NOTE = (
    "This check runs no command, writes no file, sends nothing, and adds no Activity record."
)

# The button on a guardrail finding. It opens the settings that differ from the default.
REVIEW_CURRENT_SETTINGS = "Review current settings"

# The disclosure beside a verified activity list. The body is the verified meaning above.
SIGNATURE_LIMIT_LABEL = "What a signature shows"

# Severity words for an event that stored none. A stored rank uses its own word.
_SEVERITY_WORDS = MappingProxyType(
    {
        "critical": "Critical",
        "high": "High",
        "medium": "Medium",
        "low": "Low",
        "info": "Info",
    }
)
_RISK_EVENT = frozenset({"block", "tier3"})


def severity_label(event: Mapping[str, object]) -> str:
    """The severity word an activity row shows.

    A stored rank is that rank. A block from the conversation's risk score has
    no rank, and a notice that stores none is a notice. An event that names no rule
    matched none. An event that names a rule and stores no rank did not record how
    serious that rule was.
    """
    raw = _text(event.get("severity")).strip().lower()
    if raw:
        return _SEVERITY_WORDS.get(raw, raw[:1].upper() + raw[1:])
    if _text(event.get("event_type")) in _RISK_EVENT:
        return "Conversation risk"
    if _text(event.get("event_type")) in _NOTICE_KINDS:
        return "Notice"
    if _text(event.get("rule_id")).strip():
        return "Not recorded"
    return "No rule"


def change_applies(restart: bool) -> str:
    """When one changed setting takes effect.

    A restart-bound value is what an agent started from now on uses. An agent
    already running keeps the previous value until that agent restarts. This
    does not say which of those has happened.
    """
    if restart:
        return (
            "An agent started from now on uses this. "
            "An agent already running keeps the previous value until it restarts."
        )
    return "Applies from the agent's next tool call."


def saved_effect(lead: str, names: list[str], *, also_live: bool) -> str:
    """When a save takes effect. ``names`` are the restart-bound settings that changed.

    ``lead`` is ``Saved.`` or ``Reset.`` or empty. ``also_live`` is true when the
    same save also changed a setting an agent picks up on its next tool call.
    """
    if not names:
        body = "Petasos uses it from the agent's next tool call."
    else:
        named = ", ".join(names)
        body = (
            f"An agent started from now on uses the saved value for {named}. "
            "An agent already running keeps the previous value until it restarts."
        )
        if also_live:
            body += " Every other saved change applies from the agent's next tool call."
    prefix = f"{lead} " if lead else ""
    return prefix + body


def choices_note(*, usable: bool, running: bool, paused: bool) -> str | None:
    """The line beside the two choices, or None when those choices are in effect.

    ``usable`` is false when the saved settings cannot be used. ``running`` is
    false when Hermes is not running Petasos. ``paused`` is protection paused.
    """
    if not usable:
        return CHOICES_WHEN_UNUSABLE
    if not running:
        return CHOICES_WHEN_HERMES
    if paused:
        return CHOICES_WHEN_PAUSED
    return None


SIGNATURE_MEANING = MappingProxyType(
    {
        "verified": (
            "The signature matches, so this entry says what it said when it was signed. "
            "A signature cannot show whether other entries were deleted."
        ),
        "failed": (
            "The signature does not match under this profile's current key. The entry may "
            "have been changed, written by something else, or signed with an earlier key. "
            "Treat its contents as unverified."
        ),
        "off": (
            "Not checked: this profile has no usable signing key, so this page cannot tell "
            "whether this entry was signed or has changed. Anything that can write to the "
            "profile could change it unnoticed."
        ),
        "unsigned": (
            "This entry has no signature. It may have been written before signing was set "
            "up, or by something other than Petasos. Nothing here shows which."
        ),
    }
)


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    return ""


RISK_TIERS = MappingProxyType(
    {
        "none": "Normal",
        "tier1": "Watched",
        "tier2": "Tool calls blocked",
        "tier3": "Conversation stopped",
    }
)


def flag_risk_sentence(event: Mapping[str, object]) -> str:
    """Describe the recorded conversation risk, leaving older flags unlabelled."""
    score = event.get("score")
    tier = event.get("tier")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return ""
    if not isinstance(tier, str) or tier not in RISK_TIERS:
        return ""
    return f"Conversation risk after this flag: {score:g} points. {RISK_TIERS[tier]}."


RISK_NOTE = (
    "This is for this input alone. A real conversation's score also depends on what came "
    "before and fades with time. No conversation is read or changed."
)
# What a pause leaves open, in front of the sentence about who can change settings.
OPEN_WHILE_PAUSED = (
    "While protection is paused, Petasos does not stop the agent from changing these "
    "settings. Once you resume:"
)
PIN_WHILE_PAUSED = (
    "The administrator's pin stays in force while protection is paused. Petasos checks "
    "nothing else the agent does until you resume."
)
PIN_SCOPE = (
    "The plugin's files, the Python environment and the event record still belong to "
    "this account. A pin fixes settings and the plugin list; it is not a guarantee."
)
