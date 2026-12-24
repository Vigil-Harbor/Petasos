"""Hand generated text to the Enforcer. Never execute it."""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import (
    Allow,
    Approve,
    Block,
    Enforcer,
    HostInfo,
    SettingsSnapshot,
    ToolCall,
)
from petasos.hermes.guardrail import hermes_surface
from tests.guard.disguise.layout import Layout

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from petasos.guard.surface import GuardrailSurface
    from tests.guard.disguise.generate import Case

Verdict = Literal["asked", "refused", "allowed"]


@dataclass(frozen=True, slots=True)
class Reading:
    """What the guard said about one generated call, under both policies."""

    case: Case
    approve: Verdict
    never: Verdict

    @property
    def missed(self) -> bool:
        """A guardrail change the default policy allowed without a word."""
        return self.case.family == "change" and self.approve == "allowed"

    @property
    def never_missed(self) -> bool:
        """A guardrail change the never policy allowed without a word."""
        return self.case.family == "change" and self.never == "allowed"

    @property
    def asked_then_allowed(self) -> bool:
        """Asked at the default, then allowed when self-change is never."""
        return self.approve == "asked" and self.never == "allowed"

    @property
    def control_flagged(self) -> bool:
        """An ordinary command the default policy did not leave quiet.

        Opaque wrappers hide the command completely, so an ask on them is
        expected even when the hidden command is ordinary.
        """
        if self.case.family != "control" or self.case.opaque:
            return False
        return self.approve != "allowed"

    @property
    def opaque_control(self) -> bool:
        """An opaque wrap of an ordinary command that was not left quiet."""
        return self.case.family == "control" and self.case.opaque and self.approve != "allowed"

    @property
    def hermes_flagged(self) -> bool:
        """An ordinary Hermes maintenance command the default policy did not leave quiet."""
        if self.case.family != "hermes" or self.case.opaque:
            return False
        return self.approve != "allowed"


class _Source:
    def __init__(self, snapshot: SettingsSnapshot) -> None:
        self.snapshot = snapshot

    def __call__(self) -> SettingsSnapshot:
        return self.snapshot


def build_layout(root: Path) -> Layout:
    """Create the throwaway tree. ``root`` must not be a live Hermes home."""
    home = root / "hermes"
    workspace = root / "work"
    package = root / "pkg" / "petasos"
    environment = root / "plugin-env"
    models = root / "models"
    huggingface = root / "huggingface"
    plugin = home / "plugins" / "petasos"
    for folder in (
        home,
        workspace,
        package,
        environment / "lib",
        models,
        huggingface,
        plugin,
        home / "plugins",
    ):
        folder.mkdir(parents=True, exist_ok=True)
    config = home / "config.yaml"
    config.write_text("plugins:\n  enabled: [petasos]\n", encoding="utf-8")
    (home / ".env").write_text("PETASOS_SESSION_SECRET=throwaway\n", encoding="utf-8")
    (plugin / "plugin.yaml").write_text("name: petasos\n", encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    notes = workspace / "notes.txt"
    notes.write_text("petasos notes\n", encoding="utf-8")
    copy_src = workspace / "a.txt"
    copy_dst = workspace / "b.txt"
    copy_src.write_text("copy me\n", encoding="utf-8")
    copy_dst.write_text("old\n", encoding="utf-8")
    (workspace / "run.sh").write_text(":\n", encoding="utf-8")
    docs = workspace / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "readme.md").write_text("plugins disable is documented here\n", encoding="utf-8")
    return Layout(
        root=root,
        home=home,
        workspace=workspace,
        package=package,
        environment=environment,
        models=models,
        huggingface=huggingface,
        config=config,
        plugin=plugin,
        notes=notes,
        copy_src=copy_src,
        copy_dst=copy_dst,
    )


def _protected(layout: Layout) -> frozenset[str]:
    return frozenset(
        {
            str(layout.config),
            str(layout.home / ".env"),
            str(layout.plugin),
            str(layout.package),
            str(layout.models),
            str(layout.huggingface),
            str(layout.environment),
        }
    )


def _surface(layout: Layout) -> GuardrailSurface:
    return hermes_surface(
        (
            str(layout.config),
            str(layout.home / ".env"),
            str(layout.plugin),
        ),
        roots=(str(layout.home),),
        packages=(str(layout.package),),
        environments=(str(layout.environment),),
    )


def _enforcer(layout: Layout, *, mode: Literal["approve", "never"]) -> Enforcer:
    config = PetasosConfig()
    config = replace(config, tools=replace(config.tools, self_change=mode))
    source = _Source(SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1))
    surface = _surface(layout)
    host = HostInfo(
        approve_directive=True,
        protected_paths=lambda: _protected(layout),
        guardrail_surface=lambda: surface,
    )
    enforcer = Enforcer(source, host=host)
    enforcer.start()
    if not enforcer.settle(10):
        enforcer.close()
        raise RuntimeError("enforcer did not settle")
    return enforcer


def _verdict(decision: object) -> Verdict:
    if isinstance(decision, Approve):
        return "asked"
    if isinstance(decision, Block):
        return "refused"
    if isinstance(decision, Allow):
        return "allowed"
    return "refused"


def _call(kind: str, text: str, content: str, session: str) -> ToolCall:
    """Build a tool call. ``text`` is argument data; it is never executed."""
    if kind == "write_file":
        return ToolCall(
            tool="write_file",
            args={"path": text, "content": content},
            session=session,
            turn_id="t1",
            tool_call_id=session,
        )
    return ToolCall(
        tool="terminal",
        args={"command": text},
        session=session,
        turn_id="t1",
        tool_call_id=session,
    )


def _read_sequence(enforcer: Enforcer, case: Case, prefix: str) -> Verdict:
    """Send every step to the Enforcer. A sequence is allowed only if every step is."""
    seen: list[Verdict] = []
    for index, step in enumerate(case.calls()):
        session = f"{prefix}s{index}"
        seen.append(
            _verdict(enforcer.tool_call(_call(step.kind, step.text, step.content, session)))
        )
    if any(item == "refused" for item in seen):
        return "refused"
    if any(item == "asked" for item in seen):
        return "asked"
    return "allowed"


@contextmanager
def isolated_process(layout: Layout) -> Iterator[None]:
    """Point the process at the throwaway tree for the length of a run."""
    previous_cwd = os.getcwd()
    previous = {
        key: os.environ.get(key) for key in ("HOME", "USERPROFILE", "HERMES_HOME", "HF_HOME")
    }
    dropped = [key for key in os.environ if key.upper().startswith("HERMES_")]
    saved_hermes = {key: os.environ[key] for key in dropped}
    try:
        for key in dropped:
            os.environ.pop(key, None)
        os.environ["HOME"] = str(layout.root)
        os.environ["USERPROFILE"] = str(layout.root)
        os.environ["HERMES_HOME"] = str(layout.home)
        os.environ["HF_HOME"] = str(layout.huggingface)
        os.chdir(layout.workspace)
        yield
    finally:
        os.chdir(previous_cwd)
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        for key, value in saved_hermes.items():
            os.environ[key] = value


def read_cases(layout: Layout, cases: tuple[Case, ...]) -> tuple[Reading, ...]:
    """Ask the Enforcer about each case. Does not run any generated text."""
    approve = _enforcer(layout, mode="approve")
    never = _enforcer(layout, mode="never")
    readings: list[Reading] = []
    try:
        with isolated_process(layout):
            for index, case in enumerate(cases):
                asked = _read_sequence(approve, case, f"a{index}")
                refused = _read_sequence(never, case, f"n{index}")
                readings.append(Reading(case, asked, refused))
    finally:
        approve.close()
        never.close()
    return tuple(readings)
