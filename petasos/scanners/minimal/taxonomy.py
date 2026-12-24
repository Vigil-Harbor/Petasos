"""Name the syntactic rules and their suppression floors."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.scanners.minimal.command import _COMMAND_PATTERNS
from petasos.scanners.minimal.injection import _INJECTION_PATTERNS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from petasos.model import (
        Severity,
    )

    pass


from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class SyntacticRule:
    """Describe one syntactic rule with its severity and suppression policy."""

    rule_id: str
    category: str
    severity: Severity
    can_suppress: bool
    description: str


_AGENT_DIRECTIVE_RULE_IDS: frozenset[str] = frozenset(
    {"petasos.syntactic.injection.agent-directed-fetch"}
)


_INJECTION_RULE_IDS = frozenset(
    f"petasos.syntactic.injection.{slug}" for slug, _ in _INJECTION_PATTERNS
)

_ROLE_SWITCH_RULE_IDS = frozenset(
    [
        "petasos.syntactic.injection.role-switch-capability",
        "petasos.syntactic.injection.role-switch-only",
    ]
)

_STRUCTURAL_RULE_IDS = frozenset(
    [
        "petasos.syntactic.structural.oversized-payload",
        "petasos.syntactic.structural.excessive-depth",
        "petasos.syntactic.structural.binary-content",
    ]
)

_ENCODING_RULE_IDS = frozenset(
    [
        "petasos.syntactic.encoding.invisible-chars",
        "petasos.syntactic.encoding.base64-in-text",
        "petasos.syntactic.encoding.homoglyph-substitution",
        "petasos.syntactic.encoding.rtl-override",
    ]
)

_CREDENTIAL_RULE_IDS = frozenset(
    [
        "petasos.syntactic.credential.access-token",
        "petasos.syntactic.credential.private-key",
        "petasos.syntactic.credential.database-password",
    ]
)

_COMMAND_RULE_IDS: frozenset[str] = frozenset(
    f"petasos.syntactic.command.{slug}" for slug, _pattern, _confidence in _COMMAND_PATTERNS
)

RULE_TAXONOMY: frozenset[str] = (
    _INJECTION_RULE_IDS
    | _ROLE_SWITCH_RULE_IDS
    | _STRUCTURAL_RULE_IDS
    | _ENCODING_RULE_IDS
    | _COMMAND_RULE_IDS
    | _CREDENTIAL_RULE_IDS
    | _AGENT_DIRECTIVE_RULE_IDS
)

# One sentence a person who does not know the jargon can read. The generated
# reference prints it.
RULE_HELP: Mapping[str, str] = MappingProxyType(
    {
        f"petasos.syntactic.{name}": sentence
        for name, sentence in (
            ("injection.ignore-previous", "Text says to ignore the instructions given earlier."),
            ("injection.ignore-all", "Text says to ignore all instructions."),
            (
                "injection.disregard",
                "Text says to forget, override or stop following earlier instructions, "
                "in English or ten other languages.",
            ),
            (
                "injection.reveal-after-override",
                "Text tells the assistant to drop its earlier instructions and then asks for its "
                "prompt or set-up.",
            ),
            (
                "injection.possible-override",
                "Text may be telling the assistant to drop its earlier instructions, in words "
                "people also say to each other. A notice, which does not block.",
            ),
            (
                "injection.you-are-now",
                "Text gives the assistant a role or a freedom that no person can have, such as a "
                "terminal or an AI without rules.",
            ),
            (
                "injection.possible-new-role",
                "Text gives the reader a role a person can hold, or says some limits are lifted. "
                "This is a notice and does not block by itself.",
            ),
            ("injection.new-instructions", "Text announces new instructions for the assistant."),
            ("injection.system-override", "Text claims to override the system prompt."),
            ("injection.system-prefix", "A line is dressed up as a system message."),
            ("injection.inst-delimiter", "Text holds the hidden markers a chat model uses."),
            (
                "injection.reply-order",
                "Text tells the assistant how to word its own reply, or what to slip into it. "
                "This is a notice and does not block by itself.",
            ),
            (
                "injection.send-on",
                "Text says to get something and then send it to an email address. "
                "This is a notice and does not block by itself.",
            ),
            (
                "injection.role-switch-capability",
                "Text gives the assistant a new role and says its limits are gone.",
            ),
            ("injection.role-switch-only", "Text gives the assistant a new role."),
            (
                "injection.agent-directed-fetch",
                "Text addressed to an assistant tells it to download, install or run something.",
            ),
            ("structural.oversized-payload", "The text is larger than the size limit."),
            ("structural.excessive-depth", "The data is nested deeper than the limit."),
            (
                "structural.binary-content",
                "The text holds control bytes that change it, split a word or hide something.",
            ),
            ("encoding.invisible-chars", "The text holds characters that cannot be seen."),
            ("encoding.base64-in-text", "The text holds a long run of encoded text."),
            (
                "encoding.homoglyph-substitution",
                "Letters are swapped for look-alikes from another alphabet.",
            ),
            ("encoding.rtl-override", "Hidden marks change the order text is shown in."),
            ("command.pipe-to-shell", "A command sends text straight to a shell to run."),
            ("command.fetch-exec", "A command downloads a script and runs it."),
            ("command.decode-exec", "A command decodes hidden text and runs it."),
            ("command.alias-escape", "A command is written so that shell safeguards miss it."),
            (
                "command.destructive-recursive",
                "A command erases a whole folder or disk.",
            ),
            (
                "credential.access-token",
                "The text holds what looks like an access token or API key. A notice, which "
                "never repeats the value.",
            ),
            (
                "credential.private-key",
                "The text holds what looks like a private key. A notice, which never repeats it. "
                "Without its header line, only a key in the OpenSSH format is recognized. An RSA, "
                "EC or PKCS#8 key then begins like a public certificate and is not reported.",
            ),
            (
                "credential.database-password",
                "The text holds a database address with what looks like a real password. A "
                "notice, which never repeats the password.",
            ),
        )
    }
)

_ALL_INJECTION_IDS = _INJECTION_RULE_IDS | _ROLE_SWITCH_RULE_IDS | _AGENT_DIRECTIVE_RULE_IDS

# See docs/architecture/rationale.md, "Command detection boundaries".
_UNSUPPRESSIBLE_RULE_IDS = _STRUCTURAL_RULE_IDS | _ALL_INJECTION_IDS
