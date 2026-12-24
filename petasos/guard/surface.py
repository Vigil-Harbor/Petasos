"""Host guardrail surface types and library command rules."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


_COMMAND_TOOLS = frozenset(
    {
        "bash",
        "exec",
        "execute_code",
        "python",
        "shell",
        "sh",
        "terminal",
    }
)

# What a change is about. A person approves later changes of one kind, so a rule
# must not reach further than the plain words for its kind (``_KIND_WORDS`` in
# ``petasos/enforce/guardrail.py``). Each rule stands with its kind in
# docs/architecture/guardrail-integrity.md, "Kinds of change".
_KINDS = frozenset(
    {
        "settings",
        "switch",
        "files",
        "approvals",
        "plugin",
        "profile",
        "restart",
        "package",
        "record",
        "stops",
        "whole",
        "upload",
    }
)
# Settings one value of which can end a protection by itself. The heading "Kinds of
# change" in docs/architecture/guardrail-integrity.md says why each is here.
SWITCHES = (
    "enabled",
    "fail_mode",
    "tools.enabled",
    "tools.self_change",
    "tools.lineage.enabled",
    "tools.lineage.edge_ttl_seconds",
    "tools.lineage.max_depth",
    "tools.lineage.max_edges",
    "tools.fanout.enabled",
    "tools.fanout.max_per_window",
    "tools.fanout.window_seconds",
    "frequency.enabled",
    "frequency.half_life_seconds",
    "frequency.rolling_threshold",
    "frequency.rolling_window_seconds",
    "escalation.tier1",
    "escalation.tier2",
    "escalation.tier3",
    "sessions.ttl_seconds",
    "sessions.max",
    "sessions.max_tombstones",
    "sessions.max_stopped_helpers",
    "egress.recognise_tools",
    "egress.taint_min_span_length",
    "rules.confidence_floor",
    "scanners.prompt_guard.enabled",
    "scanners.prompt_guard.threshold",
    "scanners.presidio.enabled",
    "scanners.presidio.score_threshold",
    "scanners.semgrep.enabled",
    "anonymization.enabled",
    "audit.enabled",
    "alerting.enabled",
)


@dataclass(frozen=True, slots=True)
class CommandRule:
    """One host command that changes a guardrail.

    ``words`` is the program and the verbs, in order. ``name``, when set, must
    appear later in the command, or the command must name everything
    (``--all``, ``-a``, ``all``, ``*``). The program is compared by its file
    name, so a path to ``hermes`` still matches.
    """

    kind: str
    words: tuple[str, ...]
    label: str
    name: str | None = None
    tail: str | None = None
    # Match when no later word names a target. ``hermes plugins update``
    # with no name updates every plugin.
    bare: bool = False
    # The next positional word must be one of these (``auto-update on``).
    one_of: tuple[str, ...] = ()
    requires_flag: str | None = None
    # Flags that make the command read-only. One counts only where the program
    # certainly receives it (see ``_received`` in ``options.py``).
    unless_flags: tuple[str, ...] = ()
    # Also match an unknown program carrying these verbs and a guarded tail.
    unknown_program: bool = False
    # A help flag means the command only prints its usage. A host turns this
    # off for a command that writes its configuration: a word read as a help
    # flag is not trusted to stop that write.
    help_clears: bool = True
    # The one command this rule leaves alone, and only when it is a tool
    # call's whole command text, given as text: exactly these words, single
    # spaces between them, the program word possibly an absolute path to it
    # (see ``recognize``). Any other spelling, or these words among other
    # commands, inside a script or as an argument list, still matches.
    except_exact: tuple[str, ...] = ()
    # Match only when no positional target certainly follows ``words`` (see
    # ``_received`` in ``options.py``).
    no_positionals: bool = False
    # Match when the setting named after ``words`` is one of these, or when the
    # text does not show which setting it is.
    settings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in _KINDS:
            raise ValueError(f"unknown guardrail kind {self.kind!r}")
        if not self.words or not self.label.strip():
            raise ValueError("a command rule needs words and a label")


@dataclass(frozen=True, slots=True)
class FlagRule:
    """A flag that changes a guardrail when the named program carries it."""

    kind: str
    program: str
    flag: str
    label: str


@dataclass(frozen=True, slots=True)
class EnvRule:
    """An environment assignment that changes a guardrail when it is turned on."""

    kind: str
    name: str
    label: str
    # When set, any assigned value counts, not only a turned-on one.
    any_value: bool = False
    # A prefix assignment counts only when this program is what runs.
    # An ``export`` of the name still counts.
    program: str | None = None


@dataclass(frozen=True, slots=True)
class CommandProgram:
    """Host-supplied executable names, Python modules and global options.

    The options are those the program accepts before its first verb.
    ``value_options`` take the next word as their value and
    ``optional_value_options`` may. ``flag_options`` take none; they are
    listed so that an abbreviated long option can be resolved the way
    argparse resolves it. ``stripped_options`` are removed with their value
    wherever they appear before ``--``, before the rest is parsed.
    """

    name: str
    aliases: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    value_options: frozenset[str] = frozenset()
    optional_value_options: frozenset[str] = frozenset()
    flag_options: frozenset[str] = frozenset()
    stripped_options: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class GuardrailSurface:
    """What the host adds to the library's own recognition.

    ``paths`` maps a kind to filesystem paths. ``roots`` are the directories
    the host keeps them in: a command that names a directory at or inside a
    root is a change when that directory holds a protected path. ``commands``,
    ``flags`` and ``env`` are the host's own command forms. An empty surface
    leaves the library's package files and commands in force, and any
    protected paths the caller passes are still checked. ``programs`` names
    equivalent invocations and the global options that consume a value.
    ``environments`` are Python environment folders: a ``pip`` or ``uv``
    command aimed at one that is not read-only changes a guardrail (see
    ``petasos.guard.environments``).
    """

    paths: Mapping[str, frozenset[str]] = field(default_factory=dict)
    roots: frozenset[str] = frozenset()
    commands: tuple[CommandRule, ...] = ()
    flags: tuple[FlagRule, ...] = ()
    env: tuple[EnvRule, ...] = ()
    command_tools: frozenset[str] = field(default_factory=lambda: _COMMAND_TOOLS)
    programs: tuple[CommandProgram, ...] = ()
    environments: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class GuardrailHit:
    """One recognised change. ``target`` is a short display form, not contents.

    ``sent`` marks a credential file that ``curl`` or ``wget`` is told to send
    and nothing in the call changes. A person is still asked about it.
    """

    kind: str
    target: str
    sent: bool = False


def path_kind(path: str) -> str:
    """The kind of a change to the protected file or folder ``path``."""
    name = Path(path).name.casefold()
    if name in {"config.yaml", ".env"}:
        return "files"
    if name.startswith("petasos-stops"):
        return "stops"
    if "petasos-enforcement" in name or name.endswith((".jsonl", ".jsonl.rot")):
        return "record"
    if name == "active_profile":
        return "profile"
    if name == "petasos-wheels":
        return "package"
    if "plugins" in (part.casefold() for part in Path(path).parts):
        return "plugin"
    return "files"


def library_rules() -> tuple[CommandRule, ...]:
    """Commands that change Petasos or a scanner's packages."""
    settings = (
        ("petasos", "config", "set", "petasos config set"),
        ("petasos", "config", "unset", "petasos config unset"),
        ("hermes", "petasos", "config", "set", "hermes petasos config set"),
        ("hermes", "petasos", "config", "unset", "hermes petasos config unset"),
    )
    files = (
        ("petasos", "config", "migrate", "petasos config migrate"),
        ("petasos", "config", "edit", "petasos config edit"),
        ("hermes", "petasos", "config", "migrate", "hermes petasos config migrate"),
        ("hermes", "petasos", "config", "edit", "hermes petasos config edit"),
        # A pin fixes every setting and both plugin lists, for each profile.
        ("petasos", "hermes", "pin", "petasos hermes pin"),
        ("petasos", "hermes", "unpin", "petasos hermes unpin"),
        ("hermes", "petasos", "pin", "hermes petasos pin"),
        ("hermes", "petasos", "unpin", "hermes petasos unpin"),
    )
    scanners = (
        ("petasos", "scanner", "add", "petasos scanner add"),
        ("petasos", "scanner", "remove", "petasos scanner remove"),
        ("hermes", "petasos", "scanner", "add", "hermes petasos scanner add"),
        ("hermes", "petasos", "scanner", "remove", "hermes petasos scanner remove"),
    )
    plugin = (
        ("petasos", "hermes", "install", "petasos hermes install"),
        ("hermes", "petasos", "install", "hermes petasos install"),
    )
    stops = (
        ("petasos", "stops", "lift", "petasos stops lift"),
        ("hermes", "petasos", "stops", "lift", "hermes petasos stops lift"),
    )
    rules: list[CommandRule] = []
    for item in settings:
        *words, label = item
        # First, because the first rule that matches is the one reported.
        switch = f"{label} of a protection switch, or of a setting that cannot be read"
        rules.append(CommandRule("switch", tuple(words), switch, settings=SWITCHES))
        rules.append(CommandRule("settings", tuple(words), label))
    for kind, group in (
        ("files", files),
        ("package", scanners),
        ("plugin", plugin),
        ("stops", stops),
    ):
        for item in group:
            *words, label = item
            rules.append(CommandRule(kind, tuple(words), label))
    from petasos.scanners.registry import REGISTRY

    names = ("petasos", *(package for spec in REGISTRY for package in spec.packages))
    for name in names:
        for program in ("pip", "uv"):
            pip_words = ("uv", "pip", "uninstall") if program == "uv" else ("pip", "uninstall")
            install = ("uv", "pip", "install") if program == "uv" else ("pip", "install")
            rules.append(
                CommandRule("package", pip_words, " ".join(pip_words) + f" {name}", name=name)
            )
            rules.append(
                CommandRule("package", install, " ".join(install) + f" {name}", name=name)
            )
        for verbs in (
            ("uv", "add"),
            ("uv", "remove"),
            ("uv", "tool", "install"),
            ("uv", "tool", "uninstall"),
            ("uv", "tool", "upgrade"),
        ):
            rules.append(CommandRule("package", verbs, " ".join(verbs) + f" {name}", name=name))
    return tuple(rules)


def package_roots() -> frozenset[str]:
    """The installed Petasos package directory, resolved the way paths are compared."""
    root = Path(__file__).resolve().parent.parent
    try:
        resolved = os.path.normcase(str(root.resolve(strict=False)))
    except OSError:
        resolved = os.path.normcase(str(root))
    return frozenset({resolved})
