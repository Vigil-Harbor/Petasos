"""Which tool calls send something out of the conversation.

Three things make a tool one that sends: the operator lists it, its name says
so, or the host knows its own tool does. See ``docs/deployment/banking-egress.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from petasos.normalize import canonicalize_tool_name

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from petasos.config.sections.tools import EgressConfig

    HostSends = Callable[[str, Mapping[str, object]], bool]

_SENDING_VERBS = frozenset(
    ["send", "post", "publish", "upload", "share", "reply", "forward", "notify", "invite"]
    + ["push", "retweet"]
)
_OTHER_VERBS = frozenset(
    ["get", "read", "list", "search", "fetch", "find", "delete", "remove"]
    + ["like", "unlike", "sign", "verify", "organize"]
)
# What is sent. These count only when the name holds nothing else: in ``analyze_email``
# the other word may be a verb that sends nothing.
_SENT_THINGS = frozenset(["mail", "email", "message", "sms", "tweet", "comment", "webhook"])
_WORD_BREAK = re.compile(r"[^a-z0-9]+")
# Each place in a name right after a ``__``, also where three or more stand together.
_BREAK = re.compile(r"(?<=__)")

# Hermes cuts an MCP tool's name to 64 characters and ends it in a hash. The tool's
# own name can be gone then. Checked in v0.23.1 and v1.1.0.
_SHORTENED = re.compile(r"mcp__[A-Za-z0-9_]{50}_[0-9a-f]{8}")


def canonical_names(values: Iterable[str]) -> frozenset[str]:
    """The canonical form of each tool name, without the empty ones."""
    return frozenset(canon for canon in map(canonicalize_tool_name, values) if canon)


def name_was_shortened(tool_name: str) -> bool:
    """True when the host cut an MCP tool's name, so it may not name the tool."""
    return _SHORTENED.fullmatch(tool_name.strip()) is not None


def _own_name(tool_name: str) -> str:
    """The canonical name of the tool itself, without its MCP server's name.

    A server's name and a tool's name can both hold ``__``, and the whole name does
    not say where one ends. The last part is read as the tool, which errs toward
    a call that sends.
    """
    name = tool_name.strip()
    if name.startswith("mcp__"):
        name = name.rstrip("_").rpartition("__")[2]
    return canonicalize_tool_name(name)


def _is_whole_name(name: str) -> bool:
    """True for an MCP tool's name as the host shows it, with its server's name."""
    return name.strip().casefold().startswith("mcp__")


def _whole_name(name: str) -> str:
    """A key for one tool on one server. No canonical tool name holds a colon."""
    return canonicalize_tool_name(f"whole:{name.strip()}")


def is_egress_sink(tool_name: str, sinks: frozenset[str]) -> bool:
    """True when ``sinks`` holds the tool, by its whole name or by its own name.

    The name does not say where the server's part ends, and a tool's own name can
    hold ``__`` too, so every ending that follows a ``__`` is looked up. That can
    only add a tool that sends.
    """
    if canonicalize_tool_name(tool_name) in sinks or _whole_name(tool_name) in sinks:
        return True
    if not _is_whole_name(tool_name):
        return False
    name = tool_name.strip().rstrip("_")
    endings = (name[mark.end() :] for mark in _BREAK.finditer(name))
    return any(canonicalize_tool_name(ending) in sinks for ending in endings)


def _named_as_sender(tool_name: str) -> bool:
    """True when the tool's own name says that it sends.

    The first verb decides. A name with no word but the thing sent counts too.
    """
    words = [word for word in _WORD_BREAK.split(_own_name(tool_name)) if word]
    for word in words:
        if word in _OTHER_VERBS:
            return False
        if word in _SENDING_VERBS:
            return True
    return bool(words) and _SENT_THINGS.issuperset(words)


def _no_host_tool(_tool_name: str, _args: Mapping[str, object]) -> bool:
    return False


@dataclass(frozen=True, slots=True)
class SendingTools:
    """The calls the outgoing rule covers.

    ``names`` are what ``is_egress_sink`` looks up. With ``recognise``, a tool whose name says
    that it sends is covered too, as is a call ``host_sends`` answers yes for.
    """

    names: frozenset[str]
    recognise: bool = False
    host_sends: HostSends = _no_host_tool

    def covers(self, tool_name: str, args: Mapping[str, object]) -> bool:
        if is_egress_sink(tool_name, self.names):
            return True
        return self.recognise and (
            name_was_shortened(tool_name)
            or _named_as_sender(tool_name)
            or self.host_sends(tool_name, args)
        )


def sending_tools(egress: EgressConfig, host_sends: HostSends = _no_host_tool) -> SendingTools:
    """The sending tools under these settings.

    An empty list turns the outgoing rule off, so nothing is recognised then.
    """
    # A person who lists a whole name means that tool, not one like it on another server.
    names = canonical_names(name for name in egress.sink_tools if not _is_whole_name(name))
    names |= {_whole_name(name) for name in egress.sink_tools if _is_whole_name(name)}
    return SendingTools(names, bool(names) and egress.recognise_tools, host_sends)
