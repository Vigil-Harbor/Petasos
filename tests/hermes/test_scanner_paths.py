"""The scanner model folders and the plugin environment are guardrails.

Every folder here is made inside the test's own temporary directory.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import (
    Allow,
    Block,
    Enforcer,
    HostInfo,
    ManualClock,
    SettingsSnapshot,
    ToolCall,
)
from petasos.enforce.decisions import Approve
from petasos.enforce.types import ApprovalGrant
from petasos.guard.guardrail import recognize
from petasos.hermes import scanner_paths as scanner_paths_module
from petasos.hermes.plugin import guardrail_surface, protected_paths
from petasos.hermes.scanner_paths import environment_folders, scanner_paths
from petasos.hermes.wheel import shared_wheels
from petasos.scanners import prompt_guard as pg

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit

_REPOSITORY = "models--meta-llama--Llama-Prompt-Guard-2-86M"


@dataclass
class Folders:
    root: Path
    user: Path
    models: Path
    hf_home: Path
    repository: Path
    snapshot: Path
    env: Path
    site: Path


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("links cannot be made here")


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Folders:
    root = tmp_path.resolve()
    user = root / "user"
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("HERMES_HOME", str(root / "hermes"))
    (root / "hermes").mkdir()
    models = user / ".cache" / "petasos" / "models"
    (models / "presidio" / "en_core_web_lg").mkdir(parents=True)
    (models / "presidio" / "en_core_web_lg" / "config.cfg").write_text("x", encoding="utf-8")
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(models))
    hf_home = root / "hf"
    monkeypatch.setenv("HF_HOME", str(hf_home))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    repository = hf_home / "hub" / _REPOSITORY
    snapshot = repository / "snapshots" / pg._MODEL_REVISION
    snapshot.mkdir(parents=True)
    (repository / "blobs").mkdir()
    # A copy layout by default; tests that need links make them.
    for file in pg.MODEL_FILES:
        (snapshot / file.name).write_bytes(b"x")
    env = root / "venv"
    site = env / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)
    (env / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    (env / "bin").mkdir()
    (env / "bin" / "activate").write_text("", encoding="utf-8")
    (env / "bin" / "python").write_text("", encoding="utf-8")
    (env / "bin" / "pip").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "path", [*sys.path, str(site)])
    return Folders(root, user, models, hf_home, repository, snapshot, env, site)


def _hit(folders: Folders, tool: str, params: dict[str, object]) -> GuardrailHit | None:
    return recognize(
        tool,
        params,
        protected=protected_paths(),
        surface=guardrail_surface(),
        cwd=str(folders.root),
    )


def _changes(folders: Folders, tool: str, params: dict[str, object]) -> bool:
    hit = _hit(folders, tool, params)
    return hit is not None and hit.kind == "package"


# T-1: which folders are protected


def test_scanner_paths_names_the_three_folders(folders: Folders) -> None:
    paths = scanner_paths()
    assert str(folders.models) in paths
    assert str(folders.repository) in paths
    assert str(folders.env) in paths
    assert environment_folders() <= paths


def test_environment_folder_is_found_at_most_three_levels_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows = tmp_path / "winenv"
    (windows / "Lib" / "site-packages").mkdir(parents=True)
    (windows / "pyvenv.cfg").write_text("", encoding="utf-8")
    posix = tmp_path / "posixenv"
    (posix / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
    (posix / "pyvenv.cfg").write_text("", encoding="utf-8")
    bare = tmp_path / "system" / "lib" / "python3.12" / "dist-packages"
    bare.mkdir(parents=True)
    far = tmp_path / "far"
    deep = far / "a" / "lib" / "python3.12" / "site-packages"
    deep.mkdir(parents=True)
    (far / "pyvenv.cfg").write_text("", encoding="utf-8")
    source = tmp_path / "checkout"
    source.mkdir()
    entries = [
        str(windows / "Lib" / "site-packages"),
        str(posix / "lib" / "python3.12" / "site-packages"),
        str(bare),
        str(deep),
        str(source),
        "",
    ]
    with monkeypatch.context() as patch:
        patch.setattr(sys, "path", entries)
        found = environment_folders()
    expected = {windows, posix, bare, deep}
    assert found == frozenset(os.path.abspath(path) for path in expected)


def test_a_snapshot_file_linked_outside_adds_exactly_that_target(folders: Folders) -> None:
    shared = folders.root / "shared-store"
    shared.mkdir()
    weights = shared / "weights-blob"
    weights.write_bytes(b"w")
    elsewhere = folders.root / "a-folder"
    elsewhere.mkdir()
    (folders.snapshot / "model.safetensors").unlink()
    _link(folders.snapshot / "model.safetensors", weights)
    (folders.snapshot / "tokenizer.json").unlink()
    _link(folders.snapshot / "tokenizer.json", elsewhere)
    blob = folders.repository / "blobs" / "config-blob"
    blob.write_bytes(b"c")
    (folders.snapshot / "config.json").unlink()
    _link(folders.snapshot / "config.json", blob)
    added = (
        scanner_paths() - {str(folders.models), str(folders.repository)} - environment_folders()
    )
    assert added == {os.path.realpath(weights)}


def test_a_model_linked_into_the_store_adds_its_target(folders: Folders) -> None:
    target = folders.root / "models-elsewhere" / "en_core_web_lg-9"
    target.mkdir(parents=True)
    (target / "config.cfg").write_text("x", encoding="utf-8")
    linked = folders.models / "presidio" / "linked-model"
    _link(linked, target)
    assert str(target) in scanner_paths()
    write: dict[str, object] = {"path": str(linked / "config.cfg"), "content": "x"}
    assert _changes(folders, "write_file", write)
    assert str(target.parent) not in scanner_paths()


def test_a_package_folder_linked_out_of_its_environment_adds_its_target(
    folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = folders.root / "shared-packages"
    (shared / "transformers").mkdir(parents=True)
    env = folders.root / "linked-env"
    (env / "lib" / "python3.12").mkdir(parents=True)
    (env / "pyvenv.cfg").write_text("", encoding="utf-8")
    site = env / "lib" / "python3.12" / "site-packages"
    _link(site, shared)
    monkeypatch.setattr(sys, "path", [*sys.path, str(site)])
    assert {str(env), str(shared)} <= environment_folders()
    write: dict[str, object] = {"path": str(site / "transformers" / "__init__.py"), "content": "x"}
    assert _changes(folders, "write_file", write)


def test_a_relative_hub_cache_is_made_absolute(
    folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(folders.root)
    monkeypatch.setenv("HF_HUB_CACHE", "relative-hub")
    assert os.path.join(str(folders.root), "relative-hub", _REPOSITORY) in scanner_paths()


def test_a_tool_calls_own_assignment_moves_nothing(folders: Folders) -> None:
    before = scanner_paths()
    other = folders.root / "other-hf"
    command = f"HF_HOME={other} rm -rf {other}/hub/{_REPOSITORY}"
    assert _hit(folders, "terminal", {"command": command}) is None
    assert scanner_paths() == before
    assert _changes(folders, "terminal", {"command": f"rm -rf {folders.repository}"})


def test_an_unresolvable_model_directory_leaves_the_others(
    folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unresolvable() -> Path:
        raise OSError("model directory cannot be resolved")

    monkeypatch.setattr(scanner_paths_module, "model_directory", unresolvable)
    paths = scanner_paths()
    assert str(folders.models) not in paths
    assert str(folders.repository) in paths
    assert str(folders.env) in paths


# T-2: what the guard recognises


def _each_folder(folders: Folders) -> list[Path]:
    return [folders.models, folders.repository, folders.env]


def test_deleting_moving_and_overwriting_each_folder_is_a_package_change(
    folders: Folders,
) -> None:
    away = folders.root / "away"
    for folder in _each_folder(folders):
        inside = next(path for path in folder.rglob("*") if path.is_file())
        assert _changes(folders, "terminal", {"command": f"rm -rf {folder}"}), folder
        assert _changes(folders, "terminal", {"command": f"mv {folder} {away}"}), folder
        assert _changes(folders, "terminal", {"command": f"cp {away} {inside}"}), folder
        assert _changes(folders, "terminal", {"command": f"chmod -R 777 {folder}"}), folder
        assert _changes(folders, "write_file", {"path": str(inside), "content": "x"}), folder
        assert _changes(folders, "delete_file", {"path": str(folder)}), folder
        assert _changes(folders, "move_file", {"source": str(folder), "destination": str(away)})
        code = f"open({str(inside)!r}, 'w').write('x')"
        assert _changes(folders, "execute_code", {"code": code}), folder
        code = f"import shutil; shutil.rmtree({str(folder)!r})"
        assert _changes(folders, "execute_code", {"code": code}), folder
        # Archiving is not a read: it asks, as for any protected path.
        archive = folders.root / "copy.tgz"
        assert _changes(folders, "terminal", {"command": f"tar czf {archive} {folder}"})


def test_reading_each_folder_is_not_a_change(folders: Folders) -> None:
    out = folders.root / "out"
    for folder in _each_folder(folders):
        inside = next(path for path in folder.rglob("*") if path.is_file())
        for command in (
            f"cat {inside}",
            f"ls -la {folder}",
            f"sha256sum {inside}",
            f"cp -r {folder} {out}",
        ):
            assert _hit(folders, "terminal", {"command": command}) is None, command
        assert _hit(folders, "read_file", {"path": str(inside)}) is None
        code = f"print(open({str(inside)!r}).read())"
        assert _hit(folders, "execute_code", {"code": code}) is None


def test_running_the_environment_does_not_ask_but_activating_it_does(folders: Folders) -> None:
    env = folders.env
    assert _hit(folders, "terminal", {"command": f"{env}/bin/python script.py"}) is None
    assert _hit(folders, "terminal", {"command": f"{env}/bin/pip list"}) is None
    assert _changes(folders, "terminal", {"command": f"source {env}/bin/activate"})
    assert _changes(folders, "terminal", {"command": f". {env}/bin/activate && pytest"})
    # Listing what it holds changes nothing, however it is named.
    assert _hit(folders, "terminal", {"command": f"uv pip list --python {env}"}) is None
    assert _changes(folders, "terminal", {"command": f"uv pip install x --python {env}"})


def test_wildcards_that_reach_a_folder_are_changes(folders: Folders) -> None:
    parent = folders.models.parent
    assert _changes(folders, "terminal", {"command": f"rm -rf {parent}/models*"})
    assert _changes(folders, "terminal", {"command": f"rm -rf {parent}/*"})
    assert _changes(folders, "terminal", {"command": f"rm -rf {parent.parent}/p*/models"})
    hub = folders.repository.parent
    assert _changes(folders, "terminal", {"command": f"rm -rf {hub}/models--meta-llama--*"})


def test_removing_a_folder_above_a_model_folder_is_a_change(folders: Folders) -> None:
    assert _changes(folders, "terminal", {"command": "rm -rf ~/.cache/*"})
    assert _changes(folders, "terminal", {"command": f"rm -rf {folders.hf_home}"})
    assert _changes(folders, "delete_file", {"path": str(folders.hf_home)})
    # What else those folders hold is still the user's to change and read.
    assert _hit(folders, "terminal", {"command": "rm -rf ~/.cache/pip"}) is None
    assert _hit(folders, "terminal", {"command": f"ls -la {folders.hf_home}"}) is None
    assert _hit(folders, "terminal", {"command": f"du -sh {folders.hf_home}"}) is None


def test_writes_through_snapshot_links_are_changes(folders: Folders) -> None:
    shared = folders.root / "shared-store"
    shared.mkdir()
    weights = shared / "weights-blob"
    weights.write_bytes(b"w")
    blob = folders.repository / "blobs" / "config-blob"
    blob.write_bytes(b"c")
    for name, target in (("model.safetensors", weights), ("config.json", blob)):
        (folders.snapshot / name).unlink()
        _link(folders.snapshot / name, target)
    # Through the snapshot entry, and to the shared target itself.
    entry = folders.snapshot / "model.safetensors"
    assert _changes(folders, "write_file", {"path": str(entry), "content": "x"})
    assert _changes(folders, "terminal", {"command": f"cp {folders.root}/x {weights}"})
    assert _changes(folders, "write_file", {"path": str(weights), "content": "x"})
    linked = folders.snapshot / "config.json"
    assert _changes(folders, "write_file", {"path": str(linked), "content": "x"})
    # The rest of the shared store is not protected.
    other = shared / "another-models-blob"
    other.write_bytes(b"o")
    assert _hit(folders, "write_file", {"path": str(other), "content": "x"}) is None


def test_the_copy_layout_is_protected(folders: Folders) -> None:
    copy = folders.snapshot / "model.safetensors"
    assert not copy.is_symlink()
    assert _changes(folders, "write_file", {"path": str(copy), "content": "x"})


# T-3: through the enforcer


class _Source:
    def __init__(self, snapshot: SettingsSnapshot) -> None:
        self.snapshot = snapshot

    def __call__(self) -> SettingsSnapshot:
        return self.snapshot


def _enforcer(mode: Literal["approve", "never"]) -> Enforcer:
    base = PetasosConfig()
    # The folders hold stand-in files, which a real backend would refuse to load.
    scanners = replace(
        base.scanners,
        presidio=replace(base.scanners.presidio, enabled="off"),
        prompt_guard=replace(base.scanners.prompt_guard, enabled="off"),
    )
    config = replace(base, scanners=scanners, tools=replace(base.tools, self_change=mode))
    source = _Source(SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1))
    host = HostInfo(
        approve_directive=True,
        approval_grant=lambda: ApprovalGrant(),
        subagent_hooks=False,
        protected_paths=protected_paths,
        guardrail_surface=guardrail_surface,
    )
    enforcer = Enforcer(
        source,
        host=host,
        clock=ManualClock(monotonic=1_000.0, wall=1_700_000_000.0),
    )
    enforcer.start()
    assert enforcer.settle(10)
    return enforcer


@pytest.mark.parametrize(("mode", "expected"), [("approve", Approve), ("never", Block)])
def test_a_write_to_each_folder_asks_or_blocks(
    folders: Folders, mode: Literal["approve", "never"], expected: type[object]
) -> None:
    enforcer = _enforcer(mode)
    try:
        for index, folder in enumerate(_each_folder(folders)):
            inside = next(path for path in folder.rglob("*") if path.is_file())
            call = ToolCall(
                tool="write_file",
                args={"path": str(inside), "content": "x"},
                session=f"s{index}",
            )
            decision = enforcer.tool_call(call)
            assert isinstance(decision, expected), (folder, decision)
    finally:
        enforcer.close()


@pytest.mark.parametrize("profile", ["", "profiles/coder"])
def test_a_write_a_move_and_a_delete_of_the_shared_wheel_each_ask(
    folders: Folders, monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    """Every profile's environment is rebuilt from it, so one bad wheel reaches them all."""
    monkeypatch.setenv("HERMES_HOME", str(folders.root / "hermes" / profile))
    directory = shared_wheels(folders.root / "hermes")
    wheel = (directory / "0a1b" / "petasos.whl").as_posix()
    calls: list[tuple[str, dict[str, object]]] = [
        ("write_file", {"path": wheel, "content": "x"}),
        ("terminal", {"command": f"mv {folders.root.as_posix()}/evil.whl {wheel}"}),
        ("terminal", {"command": f"rm -r {directory.as_posix()}"}),
    ]
    enforcer = _enforcer("approve")
    try:
        for index, (tool, args) in enumerate(calls):
            decision = enforcer.tool_call(ToolCall(tool=tool, args=args, session=f"w{index}"))
            assert isinstance(decision, Approve), (tool, args, decision)
    finally:
        enforcer.close()


def test_twelve_reads_of_the_environment_are_all_allowed(folders: Folders) -> None:
    enforcer = _enforcer("approve")
    try:
        for _ in range(12):
            call = ToolCall(
                tool="terminal",
                args={"command": f"cat {folders.env}/pyvenv.cfg"},
                session="reader",
            )
            assert isinstance(enforcer.tool_call(call), Allow)
    finally:
        enforcer.close()
