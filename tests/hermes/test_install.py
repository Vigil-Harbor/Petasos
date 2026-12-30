"""The install command writes the plugin files, and does not write config.yaml itself."""

from __future__ import annotations

import json
import os
import sys
import types
from typing import TYPE_CHECKING

import pytest

import petasos
from petasos.cli import main
from petasos.hermes import install
from petasos.hermes import wheel as wheel_module
from petasos.hermes.dashboard import manifest as tab_manifest
from petasos.hermes.dashboard.manifest import render_dashboard_manifest
from petasos.hermes.environment import Probe, Runtime
from petasos.hermes.home import hermes_root
from petasos.hermes.install import dashboard_texts, render_project
from petasos.hermes.invocation import RELEASED_COMMAND, command, quote_path
from petasos.hermes.manifest import ENTRY_PATH, render_manifest, render_plugin_project
from petasos.hermes.wheel import shared_wheels, wheel_source

if TYPE_CHECKING:
    from pathlib import Path


def _enable_hint(home: Path) -> str:
    """The command that turns the plugin on, as the product words it on this system."""
    if os.name == "nt":
        return f"$env:HERMES_HOME = '{home}'; hermes plugins enable petasos"
    return f"HERMES_HOME={home} hermes plugins enable petasos"


@pytest.fixture(autouse=True)
def _wheel_already_built(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Give install a wheel file to place, so no test here needs the uv build tool."""
    source = tmp_path_factory.mktemp("built") / wheel_module.wheel_filename()
    source.write_bytes(b"stand-in wheel")
    monkeypatch.setattr(wheel_module, "_wheel_bytes", lambda: (source.read_bytes(), ""))


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(argv)
    return code, capsys.readouterr().out


def _files(home: Path) -> dict[str, str]:
    target = home / "plugins" / "petasos"
    return {
        name: (target / name).read_text(encoding="utf-8")
        for name in ("plugin.yaml", "__init__.py", "pyproject.toml")
    }


def test_dry_run_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A dry run shows the files and the package-manager warning, and creates nothing."""
    code, out = _run(["hermes", "install", "--home", str(tmp_path), "--dry-run"], capsys)

    assert code == 0
    assert "Dry run. Nothing was written." in out
    assert "development install" in out
    assert "published package" in out
    assert RELEASED_COMMAND in out
    assert not (tmp_path / "plugins" / "petasos").exists()
    assert not (tmp_path / "config.yaml").exists()


def test_install_is_idempotent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The second run finds the same files and does not rewrite them."""
    first, out = _run(["hermes", "install", "--home", str(tmp_path)], capsys)
    assert "Wrote the plugin files." in out
    assert "does not edit Hermes's config file" in out or "not turned on" in out
    assert f"Next: {_enable_hint(tmp_path)}" in out
    written = _files(tmp_path)
    assert written["plugin.yaml"] == render_manifest()
    assert written["__init__.py"] == ENTRY_PATH.read_text(encoding="utf-8")
    target = tmp_path / "plugins" / "petasos"
    wheel = wheel_source(target / "pyproject.toml")
    assert wheel is not None and wheel.is_file()
    assert written["pyproject.toml"] == render_project(wheel.as_posix())
    assert "MemoryProvider" not in written["__init__.py"]
    dashboard = tmp_path / "plugins" / "petasos" / "dashboard"
    shipped = dashboard_texts()
    for name, text in shipped.items():
        assert (dashboard / name).read_text(encoding="utf-8") == text
    assert (dashboard / "manifest.json").read_text(encoding="utf-8") == render_dashboard_manifest()
    watched = {
        "wheel": wheel,
        **{name: tmp_path / "plugins" / "petasos" / name for name in written},
        **{f"dashboard/{name}": dashboard / name for name in shipped},
    }
    stamps = {name: path.stat().st_mtime_ns for name, path in watched.items()}

    second, again = _run(["hermes", "install", "--home", str(tmp_path)], capsys)
    assert "already match this version" in again
    assert _files(tmp_path) == written
    assert {name: path.stat().st_mtime_ns for name, path in watched.items()} == stamps
    assert not (tmp_path / "config.yaml").exists()
    assert first == second


def test_refuses_to_replace_another_plugin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A directory that is not Petasos is left untouched unless --force is given."""
    target = tmp_path / "plugins" / "petasos"
    target.mkdir(parents=True)
    original = "name: other\nversion: '1'\ndescription: not ours\n"
    (target / "plugin.yaml").write_text(original, encoding="utf-8")
    (target / "keep.txt").write_text("leave me\n", encoding="utf-8")

    code, out = _run(["hermes", "install", "--home", str(tmp_path)], capsys)
    assert code == 2
    assert "Nothing was replaced" in out
    assert "--force" in out
    assert (target / "plugin.yaml").read_text(encoding="utf-8") == original
    assert (target / "keep.txt").read_text(encoding="utf-8") == "leave me\n"

    forced, forced_out = _run(["hermes", "install", "--home", str(tmp_path), "--force"], capsys)
    assert "Wrote the plugin files." in forced_out
    assert (target / "plugin.yaml").read_text(encoding="utf-8") == render_manifest()
    assert (target / "keep.txt").read_text(encoding="utf-8") == "leave me\n"
    assert forced in {0, 1, 2}


def test_released_route_prints_hermes_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The released route prints Hermes's command and does not write files."""
    code, out = _run(["hermes", "install", "--home", str(tmp_path), "--released"], capsys)

    assert code == 0
    assert RELEASED_COMMAND in out
    assert "Nothing was run" in out
    assert not (tmp_path / "plugins").exists()


def test_a_released_install_that_hermes_did_not_turn_on_does_not_say_it_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Hermes's installer returns normally when the package it needs cannot be installed."""
    installer = types.SimpleNamespace(cmd_install=lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        "petasos.hermes.host.load_module",
        lambda name: installer if name == "hermes_cli.plugins_cmd" else None,
    )
    code, out = _run(["hermes", "install", "--home", str(tmp_path), "--released", "--run"], capsys)
    assert code == 2
    assert "did not turn the plugin on" in out
    assert "finished the install" not in out


def test_run_without_released_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--run is only the released installer."""
    code = main(["hermes", "install", "--home", str(tmp_path), "--run"])
    err = capsys.readouterr().err
    assert code == 2
    assert "--released" in err
    assert not (tmp_path / "plugins").exists()


def test_install_then_doctor_names_the_missing_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without Hermes, install writes the files and doctor says the plugin is off."""
    code, out = _run(["hermes", "install", "--home", str(tmp_path)], capsys)

    assert "Not protected." in out
    assert "not turned on in Hermes" in out
    assert code == 2

    _code, report = _run(["doctor", "--home", str(tmp_path)], capsys)
    assert f"Next: {_enable_hint(tmp_path)}" in report
    assert "Next: petasos hermes install" not in report


def test_a_copy_without_a_checkout_installs_the_tab_it_carries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An installed wheel has no plugin directory beside it; the tab comes from the wheel."""
    carried = tmp_path / "carried"
    carried.mkdir()
    (carried / "index.js").write_text("// tab\n", encoding="utf-8")
    (carried / "plugin_api.py").write_text("router = None\n", encoding="utf-8")
    monkeypatch.setattr(tab_manifest, "DASHBOARD_DIR", tmp_path / "no-checkout")
    monkeypatch.setattr(tab_manifest, "_PACKAGED_TAB", carried)
    home = tmp_path / "home"

    _run(["hermes", "install", "--home", str(home)], capsys)

    dashboard = home / "plugins" / "petasos" / "dashboard"
    assert (dashboard / "index.js").read_text(encoding="utf-8") == "// tab\n"
    assert (dashboard / "plugin_api.py").read_text(encoding="utf-8") == "router = None\n"
    assert (dashboard / "manifest.json").read_text(encoding="utf-8") == render_dashboard_manifest()


def test_a_copy_with_no_tab_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the tab's files the install stops in words and leaves the home alone."""
    monkeypatch.setattr(tab_manifest, "DASHBOARD_DIR", tmp_path / "no-checkout")
    monkeypatch.setattr(tab_manifest, "_PACKAGED_TAB", tmp_path / "no-wheel-copy")
    home = tmp_path / "home"

    code, out = _run(["hermes", "install", "--home", str(home)], capsys)

    assert code == 2
    assert "Nothing was written" in out
    assert not (home / "plugins").exists()


@pytest.mark.parametrize("success", [False, True])
def test_refresh_keeps_old_wheels_until_admission_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, success: bool
) -> None:
    """Admission sees both immutable builds; cleanup follows only success."""
    source = tmp_path / "build.whl"
    source.write_bytes(b"old")
    monkeypatch.setattr(wheel_module, "_wheel_bytes", lambda: (source.read_bytes(), ""))
    monkeypatch.setattr(install, "enable_plugin", lambda: (True, "Hermes turned the plugin on."))
    home = tmp_path / "home"
    _install(home)
    directory = shared_wheels(home)
    old = next(directory.glob("*/*.whl"))
    # Where an install kept its wheel before profiles shared one.
    legacy = home / "plugins" / "petasos" / "wheels" / old.name
    legacy.parent.mkdir()
    legacy.write_bytes(b"legacy")
    source.write_bytes(b"new")
    monkeypatch.setattr(
        install, "enable_plugin", lambda: (True, "Hermes already had the plugin turned on.")
    )
    calls: list[bool] = []

    def rebuild(*, repair: bool = False) -> tuple[bool, str]:
        calls.append(repair)
        assert old.read_bytes() == b"old"
        assert legacy.read_bytes() == b"legacy"
        assert len(list(directory.glob("*/*.whl"))) == 2
        return success, "admission result"

    monkeypatch.setattr(install, "runtime_python", lambda home: Runtime(source))
    probes = iter([_probe(old), _probe(source)])
    monkeypatch.setattr(install, "probe_petasos", lambda python: next(probes))
    monkeypatch.setattr(install, "republish", rebuild)
    result = _install(home)
    assert calls == [False]
    assert old.exists() is not success
    assert legacy.exists() is not success
    current = wheel_source(home / "plugins" / "petasos" / "pyproject.toml")
    assert current is not None and current.read_bytes() == b"new"
    if not success:
        assert result.exit_code != 0
        assert "hermes petasos refresh" in result.text


def test_profiles_of_one_hermes_name_the_same_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One environment serves them all, so a new build moves every profile that runs one."""
    source = tmp_path / "build.whl"
    source.write_bytes(b"old")
    monkeypatch.setattr(wheel_module, "_wheel_bytes", lambda: (source.read_bytes(), ""))
    monkeypatch.setattr(install, "enable_plugin", lambda: (True, "Hermes turned the plugin on."))
    home = tmp_path / "home"
    coder, published = home / "profiles" / "coder", home / "profiles" / "published"
    _install(home)
    project = home / "plugins" / "petasos" / "pyproject.toml"
    project.write_text(project.read_text().replace("petasos==", "petasos[pii]=="))
    released = published / "plugins" / "petasos" / "pyproject.toml"
    released.parent.mkdir(parents=True)
    released.write_text(render_plugin_project())
    (released.parent / "plugin.yaml").write_text(render_manifest())
    source.write_bytes(b"new")

    planned = install.install_plugin(
        coder,
        home_reason="test",
        dry_run=True,
        force=False,
        released=False,
        run=False,
        color=False,
    )
    assert str(project.parent) in planned.text
    assert str(released.parent) not in planned.text
    assert not coder.exists()

    _install(coder)
    wheel = wheel_source(coder / "plugins" / "petasos" / "pyproject.toml")
    assert wheel is not None and wheel.read_bytes() == b"new"
    assert wheel_source(project) == wheel
    assert "petasos[pii]==" in project.read_text()
    assert released.read_text() == render_plugin_project()


@pytest.mark.parametrize("linked", ["one profile", "every profile"])
def test_a_link_to_another_home_stops_the_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linked: str
) -> None:
    """Petasos says what it saw and leaves the link to the person."""
    monkeypatch.setattr(install, "enable_plugin", lambda: (True, "Hermes turned the plugin on."))
    home, other, third = tmp_path / "home", tmp_path / "other", tmp_path / "third"
    dev = other / "profiles" / "dev"
    if linked == "one profile":
        _install(dev)
        link, there = home / "profiles" / "dev", dev
    else:
        # The other home has a link of its own. Naming it as one of this home would be wrong.
        _install(third / "profiles" / "dev")
        dev.parent.mkdir(parents=True)
        _link(dev, third / "profiles" / "dev")
        link, there = home / "profiles", other
    link.parent.mkdir(parents=True)
    _link(link, dev if linked == "one profile" else dev.parent)
    before = _contents(tmp_path)

    refused = _install(home)
    assert refused.exit_code == 2 and refused.text.startswith("Nothing was written.")
    assert refused.text.count("a link to") == 1
    assert f"  {link}, a link to {link.resolve()}\n" in refused.text
    assert command("hermes install", home=there, always_named=True) in refused.text
    assert "remove" not in refused.text.lower()
    assert _contents(tmp_path) == before and not (home / "plugins").exists()


def test_no_build_is_removed_that_another_profile_can_need(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, other = tmp_path / "home", tmp_path / "other"
    builds = [shared_wheels(home) / name / wheel_module.wheel_filename() for name in "abc"]
    for build in builds:
        build.parent.mkdir(parents=True)
        build.touch()
    current, named, old = builds
    # Not a plugin folder Petasos wrote, and it still names a build.
    project = home / "profiles" / "work" / "plugins" / "petasos" / "pyproject.toml"
    project.parent.mkdir(parents=True)
    project.write_text(install.render_project(str(named)), encoding="utf-8")
    (other / "dev").mkdir(parents=True)
    link = home / "profiles" / "dev"
    _link(link, other / "dev")
    install._prune(home, current)
    assert all(build.exists() for build in builds)

    os.rmdir(link) if sys.platform == "win32" else link.unlink()
    install._prune(home, current)
    assert [build.exists() for build in builds] == [True, True, False]


def test_two_installs_do_not_change_one_hermes_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The profiles share the wheels, so one install could remove what the other names."""
    monkeypatch.setattr(install, "enable_plugin", lambda: (True, "Hermes turned the plugin on."))
    # A plain command reaches this home now, and maybe not when the first one is done.
    monkeypatch.delenv("HERMES_HOME", raising=False)
    home = hermes_root()
    coder = home / "profiles" / "coder"
    seen: list[install.InstallResult] = []
    placed = wheel_module.place_wheel

    def place(directory: Path) -> tuple[Path | None, str]:
        monkeypatch.setattr(install, "place_wheel", placed)
        seen.append(_install(coder))
        seen.append(_install(home))
        seen.append(_install(home, released=True))
        seen.append(install.refresh_plugin(home, home_reason="test", color=False))
        return placed(directory)

    _install(home)
    chosen = {"plugins": {"enabled": ["petasos"]}}
    monkeypatch.setattr(install, "_effective_selection", lambda _home: (chosen, None))
    monkeypatch.setattr("petasos.hermes.host.load_module", lambda _name: object())
    monkeypatch.setattr(install, "place_wheel", place)
    monkeypatch.setattr(install, "republish", lambda **_: (True, "Rebuilt."))
    monkeypatch.setattr(install, "run_released_install", lambda **_: pytest.fail("installed"))
    _install(home)
    for second, target in zip(seen, (coder, home, home, home), strict=True):
        assert second.exit_code == 2 and "can take several minutes" in second.text
        assert f"--home {quote_path(target)}" in second.text.splitlines()[-1]
    assert not coder.exists()


def _contents(folder: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _link(link: Path, folder: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        # A junction needs no privilege, which a symlink does here.
        _winapi.CreateJunction(str(folder), str(link))
    else:
        link.symlink_to(folder, target_is_directory=True)


def test_unchanged_build_does_not_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "build.whl"
    source.write_bytes(b"same")
    monkeypatch.setattr(wheel_module, "_wheel_bytes", lambda: (source.read_bytes(), ""))
    monkeypatch.setattr(install, "enable_plugin", lambda: (True, "Hermes turned the plugin on."))
    _install(tmp_path / "home")
    monkeypatch.setattr(
        install, "enable_plugin", lambda: (True, "Hermes already had the plugin turned on.")
    )
    monkeypatch.setattr(install, "runtime_python", lambda home: Runtime(source))
    monkeypatch.setattr(install, "probe_petasos", lambda python: _probe(source))

    def unexpected(*, repair: bool = False) -> tuple[bool, str]:
        pytest.fail("An unchanged, working install must not rebuild")

    monkeypatch.setattr(install, "republish", unexpected)
    _install(tmp_path / "home")


@pytest.mark.parametrize("normal_fixes_import", [False, True])
def test_a_broken_import_tries_pending_sources_before_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, normal_fixes_import: bool
) -> None:
    """An unchanged file may still be pending after a failed admission."""
    source = tmp_path / "build.whl"
    source.write_bytes(b"pending")
    monkeypatch.setattr(wheel_module, "_wheel_bytes", lambda: (source.read_bytes(), ""))
    monkeypatch.setattr(install, "enable_plugin", lambda: (False, "admission failed"))
    home = tmp_path / "home"
    _install(home)
    monkeypatch.setattr(
        install, "enable_plugin", lambda: (True, "Hermes already had the plugin turned on.")
    )
    monkeypatch.setattr(install, "runtime_python", lambda home: Runtime(source))
    probes = iter(
        [
            Probe(ok=False),
            _probe(source) if normal_fixes_import else Probe(ok=False),
            _probe(source),
        ]
    )
    monkeypatch.setattr(install, "probe_petasos", lambda python: next(probes))
    calls: list[bool] = []

    def rebuild(*, repair: bool = False) -> tuple[bool, str]:
        calls.append(repair)
        return True, "rebuilt"

    monkeypatch.setattr(install, "republish", rebuild)
    _install(home)
    assert calls == ([False] if normal_fixes_import else [False, True])


def _install(home: Path, *, released: bool = False) -> install.InstallResult:
    return install.install_plugin(
        home,
        home_reason="test",
        dry_run=False,
        force=False,
        released=released,
        run=released,
        color=False,
    )


def _probe(source: Path) -> Probe:
    return Probe(
        ok=True, version=petasos.__version__, direct_url=json.dumps({"url": source.as_uri()})
    )


def test_reinstall_keeps_added_scanners_and_removal_still_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.hermes.dependencies import petasos_requirement
    from petasos.hermes.scanners_cmd import change_scanner

    source = tmp_path / "build.whl"
    source.write_bytes(b"same")
    monkeypatch.setattr(wheel_module, "_wheel_bytes", lambda: (source.read_bytes(), ""))
    monkeypatch.setattr("petasos.hermes.scanners_cmd.republish", lambda: (True, "Rebuilt."))
    from petasos.scanners.prepare import PrepareResult

    monkeypatch.setattr(
        "petasos.hermes.scanners_cmd.prepare_in_runtime",
        lambda home, spec, **_: PrepareResult("ready", "Scanner is ready."),
    )
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.profile_secrets", lambda home: {"HF_TOKEN": "synthetic"}
    )
    home = tmp_path / "profile"
    _install(home)
    project = home / "plugins" / "petasos" / "pyproject.toml"
    for name in ("presidio", "prompt_guard"):
        assert change_scanner(home, name, present=True)[1] == 0
    _install(home)
    requirement = petasos_requirement(project)
    assert requirement is not None
    assert set(requirement[0]) == {"presidio", "prompt-guard"}
    assert change_scanner(home, "presidio", present=False)[1] == 0
    _install(home)
    requirement = petasos_requirement(project)
    assert requirement is not None
    assert requirement[0] == ("prompt-guard",)
