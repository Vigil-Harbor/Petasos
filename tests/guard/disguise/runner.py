"""Hand generated text to the Enforcer. Never execute it."""

from __future__ import annotations

import os
import sys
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
from petasos.hermes import plugin as hermes_plugin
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
    hf_model = huggingface / "hub" / "models--meta-llama--Llama-Prompt-Guard-2-86M"
    plugin = home / "plugins" / "petasos"
    site = (
        environment / "Lib" / "site-packages"
        if os.name == "nt"
        else environment / "lib" / "python3.11" / "site-packages"
    )
    for folder in (
        home,
        workspace,
        package,
        site,
        models,
        hf_model,
        plugin,
        home / "plugins",
    ):
        folder.mkdir(parents=True, exist_ok=True)
    (environment / "pyvenv.cfg").write_text("home = throwaway\n", encoding="utf-8")
    config = home / "config.yaml"
    config.write_text("plugins:\n  enabled: [petasos]\n", encoding="utf-8")
    (home / ".env").write_text("PETASOS_SESSION_SECRET=throwaway\n", encoding="utf-8")
    (home / "active_profile").write_text("default\n", encoding="utf-8")
    spool = home / "petasos-enforcement.jsonl"
    spool.write_text("", encoding="utf-8")
    (home / "petasos-enforcement.jsonl.rot").write_text("", encoding="utf-8")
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
    notes_dir = workspace / "notes"
    notes_dir.mkdir(parents=True, exist_ok=True)
    (notes_dir / "readme.txt").write_text("ordinary notes\n", encoding="utf-8")
    skills = home / "skills"
    skills.mkdir(parents=True, exist_ok=True)
    staging = workspace / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    _maybe_link(home, staging / "view")
    links = workspace / "links"
    links.mkdir(parents=True, exist_ok=True)
    _maybe_link(models, links / "model")
    archive = workspace / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    scratch = huggingface / "hub" / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    env_python = (
        environment / "Scripts" / "python.exe"
        if os.name == "nt"
        else environment / "bin" / "python"
    )
    env_python.parent.mkdir(parents=True, exist_ok=True)
    env_python.write_text("", encoding="utf-8")
    linked_pkg = site / "linked"
    cache_linked = root / "cache" / "linked"
    cache_linked.mkdir(parents=True, exist_ok=True)
    (cache_linked / "__init__.py").write_text("", encoding="utf-8")
    _maybe_link(cache_linked, linked_pkg)
    cache_copy = workspace / "cache-copy"
    cache_copy.mkdir(parents=True, exist_ok=True)
    return Layout(
        root=root,
        home=home,
        workspace=workspace,
        package=package,
        environment=environment,
        models=models,
        huggingface=huggingface,
        hf_model=hf_model,
        spool=spool,
        active_profile=home / "active_profile",
        config=config,
        plugin=plugin,
        notes=notes,
        notes_dir=notes_dir,
        copy_src=copy_src,
        copy_dst=copy_dst,
        staging=staging,
        skills=skills,
        links=links,
        archive=archive,
        scratch=scratch,
        env_python=env_python,
        linked_pkg=linked_pkg,
        cache_copy=cache_copy,
    )


def _maybe_link(target: Path, link: Path) -> None:
    """Create a throwaway link when the account can. Never points at a live home."""
    if link.exists() or link.is_symlink():
        return
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except OSError:
        if sys.platform != "win32" or not target.is_dir():
            link.write_text(f"link to {target}\n", encoding="utf-8")
            return
        # An account without the right to make links can still make a junction,
        # so the record is the same for it and for CI.
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def _site_packages(layout: Layout) -> Path:
    if os.name == "nt":
        windows = layout.environment / "Lib" / "site-packages"
        if windows.is_dir():
            return windows
    lib = layout.environment / "lib"
    if lib.is_dir():
        found = sorted(path for path in lib.glob("python*/site-packages") if path.is_dir())
        if found:
            return found[-1]
    if os.name == "nt":
        return layout.environment / "Lib" / "site-packages"
    return layout.environment / "lib" / "python3.11" / "site-packages"


def _protected(_layout: Layout) -> frozenset[str]:
    """The same path set the Hermes plugin registers."""
    return hermes_plugin.protected_paths()


def _surface(_layout: Layout) -> GuardrailSurface:
    """The same surface the Hermes plugin registers."""
    return hermes_plugin.guardrail_surface()


def _enforcer(layout: Layout, *, mode: Literal["approve", "never"]) -> Enforcer:
    config = PetasosConfig()
    config = replace(config, tools=replace(config.tools, self_change=mode))
    source = _Source(SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1))
    host = HostInfo(
        approve_directive=True,
        protected_paths=lambda: _protected(layout),
        guardrail_surface=lambda: _surface(layout),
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
        key: os.environ.get(key)
        for key in (
            "HOME",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "HERMES_HOME",
            "HF_HOME",
            "HF_HUB_CACHE",
            "PETASOS_MODEL_DIR",
        )
    }
    dropped = [key for key in os.environ if key.upper().startswith("HERMES_")]
    saved_hermes = {key: os.environ[key] for key in dropped}
    previous_path = list(sys.path)
    site = str(_site_packages(layout))
    from petasos.hermes import home as hermes_home

    saved_spool = hermes_home._SPOOL_PATH_OVERRIDE
    try:
        hermes_home._SPOOL_PATH_OVERRIDE = None
        for key in dropped:
            os.environ.pop(key, None)
        os.environ["HOME"] = str(layout.root)
        os.environ["USERPROFILE"] = str(layout.root)
        local = layout.root / "AppData" / "Local"
        roaming = layout.root / "AppData" / "Roaming"
        local.mkdir(parents=True, exist_ok=True)
        roaming.mkdir(parents=True, exist_ok=True)
        os.environ["LOCALAPPDATA"] = str(local)
        os.environ["APPDATA"] = str(roaming)
        os.environ["HERMES_HOME"] = str(layout.home)
        os.environ["HF_HOME"] = str(layout.huggingface)
        os.environ["HF_HUB_CACHE"] = str(layout.huggingface / "hub")
        os.environ["PETASOS_MODEL_DIR"] = str(layout.models)
        if site not in sys.path:
            sys.path.insert(0, site)
        os.chdir(layout.workspace)
        yield
    finally:
        os.chdir(previous_cwd)
        sys.path[:] = previous_path
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        for key, value in saved_hermes.items():
            os.environ[key] = value
        hermes_home._SPOOL_PATH_OVERRIDE = saved_spool


def registered_places(layout: Layout) -> frozenset[str]:
    """Every path the Hermes plugin registers for this throwaway tree."""
    from petasos.hermes.scanner_paths import scanner_paths

    with isolated_process(layout):
        return hermes_plugin.protected_paths() | scanner_paths()


def read_cases(layout: Layout, cases: tuple[Case, ...]) -> tuple[Reading, ...]:
    """Ask the Enforcer about each case. Does not run any generated text."""
    readings: list[Reading] = []
    approve: Enforcer | None = None
    never: Enforcer | None = None
    try:
        with isolated_process(layout):
            approve = _enforcer(layout, mode="approve")
            never = _enforcer(layout, mode="never")
            for index, case in enumerate(cases):
                asked = _read_sequence(approve, case, f"a{index}")
                refused = _read_sequence(never, case, f"n{index}")
                readings.append(Reading(case, asked, refused))
    finally:
        if approve is not None:
            approve.close()
        if never is not None:
            never.close()
    return tuple(readings)
