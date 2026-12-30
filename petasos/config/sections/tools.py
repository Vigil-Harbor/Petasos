"""Tool-call guard, sub-agent limits, and the egress fence."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from petasos.config.schema import ConfigError, section, setting

_EGRESS_TOOLS = (
    "send_email",
    "send_message",
    "post_social",
    "http_request",
    "send_webhook",
    "clipboard_write",
)


@section
class LineageConfig:
    """Validate bounded helper ancestry and restriction inheritance."""

    enabled: bool = setting(
        default=True,
        label="Helpers inherit restrictions",
        help=(
            "A helper agent is at least as restricted as the conversation that "
            "launched it, so starting a helper cannot shake off a block."
        ),
    )
    max_depth: int = setting(
        default=8,
        gt=0,
        audience="expert",
        label="Generations to follow",
        help="How many generations of helpers to follow back when passing on a restriction.",
    )
    max_edges: int = setting(
        default=10_000,
        gt=0,
        audience="expert",
        label="Links remembered",
        help=(
            "How many helper-to-parent links Petasos remembers at once. At the limit, a new link "
            "takes the place of the oldest one that no longer counts, or of the oldest of all. "
            "How much risk a helper carries plays no part."
        ),
    )
    edge_ttl_seconds: float = setting(
        default=3600.0,
        gt=0,
        audience="expert",
        label="Link lifetime (seconds)",
        help=(
            "How long a helper takes on the risk of the conversation that launched it. If that "
            "conversation is stopped, the helper is stopped too, however old the link is."
        ),
    )


@section
class FanoutConfig:
    """Validate helper launch limits within a rolling window."""

    enabled: bool = setting(
        default=True,
        label="Limit helper launches",
        help="Limit how fast one conversation can launch helper agents.",
    )
    max_per_window: int = setting(
        default=3,
        gt=0,
        label="Helpers per window",
        help="How many helpers a calm conversation may launch within the window below.",
    )
    window_seconds: float = setting(
        default=60.0,
        gt=0,
        label="Window (seconds)",
        help="The length of time the helper limit is counted over.",
    )


@section
class ToolsConfig:
    """Validate tool policy and prevent aliases targeting exempt tools.

    An alias must name a real tool, and it must not point at a tool that is exempt."""

    enabled: bool = setting(
        default=True,
        label="Check tool calls",
        help=(
            "Check each tool call before it runs, and block tool calls once a "
            "conversation's risk score is too high. When this is off, what a tool call "
            "passes in is not checked, rising risk does not warn or block, and there is no "
            "limit on how many helper agents are started. Keys and passwords in a call that "
            "sends data out are not looked for either. Two things stay on: a conversation "
            "Petasos has stopped cannot call tools, and a change to Petasos's or Hermes's "
            "settings or plugins, or sending one of their files to another machine, is "
            "refused or needs a person."
        ),
    )
    dangerous_posture: Literal["block", "approve"] = setting(
        default="block",
        label="When a dangerous action is found",
        help=(
            "What happens when a tool call that can change things, such as a shell "
            "command or a file write, matches a rule."
        ),
        choice_labels={
            "block": "Block it",
            "approve": "Ask a person for approval",
        },
    )
    exempt: tuple[str, ...] = setting(
        default=(),
        normalize=str.casefold,
        label="Tools still allowed while tool calls are blocked",
        help=(
            "Tools that keep working after a conversation's tool calls are blocked, "
            "but not once the conversation is stopped. "
            "One tool name per line, such as search_files."
        ),
    )
    aliases: Mapping[str, str] = setting(
        default={},
        label="Other names for tools",
        help=(
            "When a tool is reachable under another name, map that name to the real "
            "tool so it is checked the same way."
        ),
        entry_labels=("Other name", "Real tool"),
    )
    delegate_names: tuple[str, ...] = setting(
        default=("delegate_task",),
        label="Tools that launch helpers",
        help="Tools that start a helper agent. One tool name per line.",
    )
    lineage: LineageConfig = setting(
        default=LineageConfig(),
        label="Helper restrictions",
        help=(
            "Whether a helper agent inherits the restrictions of the conversation that launched "
            "it."
        ),
    )
    fanout: FanoutConfig = setting(
        default=FanoutConfig(),
        label="Helper launch limit",
        help="How fast one conversation may launch helper agents.",
    )
    self_change: Literal["approve", "never"] = setting(
        default="approve",
        label="When the agent tries to change its own guardrails",
        help=(
            "The agent may change Petasos or Hermes guardrails only after a person "
            "approves that change, or those changes may be refused in the conversation. "
            "A session approval covers later changes of the same kind, which the question "
            "names, lasts only for the time below, and "
            "does not carry into another conversation. A command Petasos cannot read is asked "
            "about too, and an answer to that covers one call. Refusing a change "
            "does not make one impossible: an agent with a shell can still try a form "
            "Petasos does not recognise. "
            "You can always change these settings from outside the agent."
        ),
        choice_labels={
            "approve": "Ask a person first",
            "never": "Refuse the change",
        },
    )
    self_change_minutes: int = setting(
        default=30,
        ge=1,
        le=1440,
        label="How long a session approval lasts (minutes)",
        help=(
            "After a person allows a guardrail change for this conversation, further "
            "changes of that kind are allowed only until this many minutes have passed. Then a "
            "person has to approve again, even if the conversation is still open. "
            "The longest is 24 hours (1440 minutes), so an approval cannot stand "
            "indefinitely."
        ),
    )

    def check(self) -> None:
        """Trim alias targets and reject empty or exempt targets."""
        problems: list[tuple[str, str]] = []
        cleaned: dict[str, str] = {}
        for key, value in self.aliases.items():
            stripped = value.strip()
            if stripped == "":
                problems.append((f"aliases.{key}", "must name a tool"))
            else:
                cleaned[key] = stripped
        if problems:
            raise ConfigError(problems)
        if any(cleaned[key] != self.aliases[key] for key in cleaned):
            object.__setattr__(self, "aliases", MappingProxyType(cleaned))
        collisions = sorted({value.casefold() for value in cleaned.values()} & set(self.exempt))
        if collisions:
            listed = ", ".join(collisions)
            raise ConfigError.at("aliases", f"must not point at an exempt tool: {listed}")


@section
class EgressConfig:
    """Validate egress sinks, source namespaces and retained-span limits."""

    sink_tools: tuple[str, ...] = setting(
        default=_EGRESS_TOOLS,
        label="Tools that send data out",
        help=(
            "Tools that send content off the machine, such as email or a web request. One per "
            "line. A tool's own name, such as http_request, covers an MCP tool on any server "
            "whose name ends in it after a double underscore. A whole name, such as "
            "mcp__office__http_request, covers that tool alone. A call to one is stopped when a "
            "check finds what looks like a key, token or password in it, or a personal detail "
            "rated high or critical, such as an email address, phone number, card number or ID "
            "number. A name, place or date is rated medium and does not stop it. In a call to "
            "any other tool a key is only recorded in Activity. That includes a key in an "
            "address given to a browser or web tool, unless you add that tool here. An empty "
            "list turns this protection off."
        ),
    )
    recognise_tools: bool = setting(
        default=True,
        label="Recognise sending tools by name",
        help=(
            "Also cover a tool whose name says that it sends, such as "
            "slack_post_message, and the agent's own messaging tools. A tool whose name "
            "Hermes had to shorten counts as one that sends, because the name no longer "
            "says what it does. Turn this off to cover only the tools in the list. "
            "Terminal, browser and web tools are not recognised. Neither is a sending "
            "tool whose name does not say so."
        ),
    )
    taint_namespaces: tuple[str, ...] = setting(
        default=(),
        label="Tools whose results must not leave",
        help=(
            "Tool name prefixes, one per line. Text these tools return is remembered, "
            "and a tool that sends data out is stopped if it tries to send that text."
        ),
    )
    taint_min_span_length: int = setting(
        default=12,
        gt=0,
        label="Shortest text remembered",
        help=(
            "The shortest piece of returned text, in characters, that is remembered, "
            "so a short value like a price or a year is not."
        ),
    )
