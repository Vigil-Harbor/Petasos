"""Put the Petasos plugin in place for one Hermes profile.

The development route writes the plugin files and the dashboard tab from
this install, and turns the plugin on through Hermes. The released route
prints Hermes's own install command, and runs it only when asked. Neither
route writes ``config.yaml`` itself.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import petasos
from petasos.hermes.dashboard.manifest import render_dashboard_manifest, tab_source
from petasos.hermes.dependencies import ChangeBlocked, change_lock, petasos_requirement
from petasos.hermes.doctor import Report, examine, render_text
from petasos.hermes.doctor_support import (
    enable_advice,
    plugin_lists,
    read_config,
    reader_available,
    rebuild_command,
    refresh_command,
    use_home,
)
from petasos.hermes.environment import Probe, probe_petasos, republish, runtime_python
from petasos.hermes.file_write import atomic_write
from petasos.hermes.home import leads_outside, profile_directories
from petasos.hermes.invocation import RELEASED_SPEC, command, released_command
from petasos.hermes.manifest import entry_source, render_manifest
from petasos.hermes.settings import PLUGIN_ID
from petasos.hermes.target import profile_home
from petasos.hermes.wheel import (
    place_wheel,
    prune_wheels,
    shared_wheels,
    wheel_filename,
    wheel_source,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_NAME_LINE = re.compile(r"(?m)^name:\s*(\S+)\s*$")


@dataclass(frozen=True, slots=True)
class InstallResult:
    """What an install did, plus the doctor report when one was run.

    ``exit_code`` is 0 when a dry run finished or the doctor verdict is
    protected. A refusal to overwrite, or a doctor verdict that is not
    protected, is 2. Warnings from the doctor and a saved build still waiting
    for Hermes are 1. A verified refresh is 0.
    """

    text: str
    exit_code: int
    report: Report | None = None


def install_plugin(
    home: Path,
    *,
    home_reason: str,
    dry_run: bool,
    force: bool,
    released: bool,
    run: bool,
    color: bool,
    tell: Callable[[str], None] | None = None,
) -> InstallResult:
    """Install or refresh Petasos for ``home`` and return the text to print.

    ``tell`` is given the home and what will be written to it before the first
    write. The returned text then leaves that part out.
    """
    if released:
        return _released(
            home, home_reason=home_reason, dry_run=dry_run, run=run, color=color, tell=tell
        )
    try:
        return _development(
            home,
            home_reason=home_reason,
            dry_run=dry_run,
            force=force,
            color=color,
            tell=tell,
        )
    except (OSError, UnicodeError) as exc:
        detail = " ".join(str(exc).splitlines())
        return InstallResult(
            f"The install could not finish ({detail}). "
            f"Retry: {command('hermes install', home=home)}\n",
            2,
        )


def render_project(wheel: str, *, extras: tuple[str, ...] = ()) -> str:
    """The plugin ``pyproject.toml`` for a copy this Petasos wrote.

    The dependency is this version, taken from the file ``wheel`` names, which
    is a full path or one relative to the plugin directory. Hermes installs
    that file into the environment it runs. A bare name would let a package
    index supply a different build of the same version.
    """
    version = petasos.__version__
    bracket = "[" + ",".join(extras) + "]" if extras else ""
    return (
        "[project]\n"
        'name = "petasos-hermes-plugin"\n'
        f'version = "{version}"\n'
        'description = "Hermes directory plugin. Behaviour lives in the petasos wheel."\n'
        'requires-python = ">=3.11"\n'
        f'dependencies = ["petasos{bracket}=={version}"]\n'
        "\n"
        "[tool.uv]\n"
        "package = false\n"
        "\n"
        "[tool.uv.sources]\n"
        f"petasos = {{ path = {json.dumps(wheel, ensure_ascii=False)} }}\n"
    )


def plugin_dir(home: Path) -> Path:
    """The directory Hermes loads for this profile."""
    return home / "plugins" / PLUGIN_ID


def _told(lines: list[str], tell: Callable[[str], None] | None) -> list[str]:
    """Hand ``lines`` to ``tell`` now, and return the lines still to be printed."""
    if tell is None:
        return lines
    tell("\n".join(lines) + "\n")
    return []


def _links_out(home: Path) -> list[Path]:
    """The links that bring profiles from outside this Hermes home into it.

    When the folder of all profiles is one, a profile in it can be a link of the
    other home, so it alone is named.
    """
    base = profile_home(home, "default")
    folder = base / "profiles"
    if leads_outside(base, folder):
        return [folder]
    return [each for each in profile_directories(base) if leads_outside(base, each)]


def _sharing_plugins(home: Path) -> list[Path]:
    """The plugin directories of the other profiles that run a local Petasos wheel.

    A profile that is a link out of this home is left out. A command that was
    given this home does not write to it.
    """
    base = profile_home(home, "default")
    found: list[Path] = []
    for other in (base, *profile_directories(base)):
        target = plugin_dir(other)
        if (
            other.resolve() != home.resolve()
            and not leads_outside(base, other)
            and target.resolve().is_relative_to(other.resolve())
            and _owned(target)[0]
            and wheel_source(target / "pyproject.toml") is not None
        ):
            found.append(target)
    return found


def _prune(home: Path, wheel: Path) -> None:
    """Remove the builds no plugin names. With a link out of this home, remove none.

    What is behind the link can name a build kept here, and not all of it is seen.
    """
    if _links_out(home):
        return
    base = profile_home(home, "default")
    sources = [
        wheel_source(plugin_dir(each) / "pyproject.toml")
        for each in (base, *profile_directories(base))
    ]
    prune_wheels(
        wheel,
        directories=[
            shared_wheels(home),
            *(target / "wheels" for target in (plugin_dir(home), *_sharing_plugins(home))),
        ],
        keep=[source for source in sources if source is not None],
    )


def _development(
    home: Path,
    *,
    home_reason: str,
    dry_run: bool,
    force: bool,
    color: bool,
    tell: Callable[[str], None] | None,
) -> InstallResult:
    target = plugin_dir(home)
    if leads_outside(profile_home(home, "default"), home):
        return InstallResult(
            f"Nothing was written. {home} is a link to {home.resolve()}, which can belong to "
            "another Hermes. If you mean that folder, run: "
            f"{command('hermes install', home=home.resolve(), always_named=True)}\n",
            2,
        )
    if target.is_symlink() or not target.resolve().is_relative_to(home.resolve()):
        return InstallResult(
            f"Nothing was written. The plugin directory {target} is a symlink "
            "or resolves outside the selected home. Remove the link before installing.\n",
            2,
        )
    wheels = shared_wheels(home)
    if wheels.is_symlink():
        return InstallResult(
            f"Nothing was written. The wheel directory {wheels} is a symlink. "
            "Remove the link before installing.\n",
            2,
        )
    entry = entry_source()
    if entry is None or tab_source() is None:
        text = (
            "Nothing was written. This copy of Petasos does not carry the plugin's "
            "files, so it cannot set up a profile.\n"
            f"Next: reinstall Petasos, then run {command('hermes install', home=home)} again.\n\n"
        )
        report = examine(home, home_reason=home_reason)
        text += render_text(report, verbose=False, color=color)
        return InstallResult(text=text, exit_code=2, report=report)
    owned, why = _owned(target)
    links = _links_out(home)
    if links:
        return InstallResult(_other_home(home, links), 2)
    others = _sharing_plugins(home)
    sharing = [
        "Hermes gives every profile here one environment, so these profiles move to "
        "this build as well:",
        *(f"  {other}" for other in others),
    ]
    lines = [
        f"Petasos will set up protection for {home} ({home_reason}).",
        "",
        "This is the development install, for a copy of Petasos that is not the "
        "published package. It writes the plugin files and this copy's wheel, and "
        "Hermes installs that wheel into the environment a new Hermes process runs.",
        f"For the published release, run: {released_command(home)}",
        "",
        "It will write:",
        f"  {target / 'plugin.yaml'}",
        f"  {target / '__init__.py'}",
        f"  {target / 'pyproject.toml'}",
        *[f"  {target / 'dashboard' / name}" for name in dashboard_texts()],
        f"  {wheels / '<digest>' / wheel_filename()}",
        *(sharing if others else []),
        "It will turn the plugin on through Hermes.",
        "Running this again refreshes those files to this version of Petasos.",
        "A Hermes process that is already running keeps its old environment "
        "until it starts again.",
    ]
    if not owned and not force:
        lines.extend(
            [
                "",
                "Nothing was written.",
                why,
                f"Next: {command('hermes install', home=home)} --force",
            ]
        )
        text = "\n".join(lines) + "\n"
        report = examine(home, home_reason=home_reason)
        text += "\n" + render_text(report, verbose=False, color=color)
        return InstallResult(text=text, exit_code=2, report=report)
    if dry_run:
        lines.extend(["", "Dry run. Nothing was written."])
        text = "\n".join(lines) + "\n"
        report = examine(home, home_reason=home_reason)
        text += "\nCurrent check, before any change:\n\n"
        text += render_text(report, verbose=False, color=color)
        return InstallResult(text=text, exit_code=0, report=report)
    lines = _told(lines, tell)
    try:
        with change_lock(home):
            return _write_build(home, entry, lines, home_reason=home_reason, color=color)
    except ChangeBlocked as exc:
        again = command("hermes install", home=home, always_named=True)
        return InstallResult(f"{exc} {again}\n", 2)


def _other_home(home: Path, links: list[Path]) -> str:
    """What the links are and where they lead. What to do about them is not Petasos's to say."""
    lines = [
        "Nothing was written. Petasos installs into one home at a time, and "
        f"{profile_home(home, 'default')} has a link that leads outside it:"
    ]
    for link in links:
        there = Path(os.path.realpath(link))
        lines.append(f"  {link}, a link to {there}")
        if link.name == "profiles" and there.name == "profiles":
            there = there.parent
        again = command("hermes install", home=there, always_named=True)
        lines.append(f"  To install Petasos there instead, run: {again}")
    lines.append("Whether a link stays is for you to decide. Nothing behind it was changed.")
    return "\n".join(lines) + "\n"


def _write_build(
    home: Path, entry: Path, lines: list[str], *, home_reason: str, color: bool
) -> InstallResult:
    """Place the wheel, point every profile at it, and let Hermes build its environment."""
    target = plugin_dir(home)
    others = _sharing_plugins(home)
    try:
        wheel, problem = place_wheel(shared_wheels(home))
    except OSError as exc:
        return _save_failure(home, exc)
    if wheel is None:
        lines.extend(["", problem, "Nothing was turned on."])
        text = "\n".join(lines) + "\n\n"
        report = examine(home, home_reason=home_reason)
        text += render_text(report, verbose=False, color=color)
        return InstallResult(text=text, exit_code=2, report=report)
    try:
        previous = wheel_source(target / "pyproject.toml")
        text = entry.read_text(encoding="utf-8")
        written = _write_tree(target, entry=text, wheel=wheel)
        moved = [other for other in others if _write_tree(other, entry=text, wheel=wheel)]
    except OSError as exc:
        return _save_failure(home, exc)
    if written:
        lines.append("")
        lines.append("Wrote the plugin files.")
    else:
        lines.append("")
        lines.append("The plugin files already match this version of Petasos.")
    from petasos.hermes.host import load_module

    pending = False
    finish = ""
    with use_home(home):
        enabled, enable_message = enable_plugin()
        lines.append(enable_message)
        changed = written or bool(moved) or previous != wheel
        if enabled:
            # Turning the plugin on admitted the files just written. Only a
            # plugin that was already on has an environment that predates them.
            was_on = "already" in enable_message
            refreshed, messages = _refresh_build(home, wheel, source_changed=changed and was_on)
            lines.extend(messages)
            pending = not refreshed
        else:
            document, selection_problem = _effective_selection(home)
            on, off = plugin_lists(document)
            if selection_problem is not None:
                pending = True
                lines.append(f"The files are saved. {selection_problem}")
                if not reader_available():
                    # Whether the plugin is on is not known, so the step is right either way.
                    finish = rebuild_command(home)
            elif PLUGIN_ID in on and PLUGIN_ID not in off:
                runtime = runtime_python(home)
                probe = probe_petasos(runtime.python) if runtime is not None else None
                matches = probe.matches_wheel(wheel) if probe is not None and probe.ok else None
                if matches is True and not changed:
                    lines.append(
                        "The plugin is already turned on, and the environment a new "
                        "Hermes process runs already holds this build."
                    )
                else:
                    pending = True
                    if matches is False:
                        lines.append(
                            "The new build is saved. Hermes still runs the earlier build. "
                            "The earlier build is still checking tool calls."
                        )
                    else:
                        lines.append(
                            "The new files are saved and the plugin is already turned on. "
                            "This command could not confirm that Hermes runs them."
                        )
                    finish = _build_command(home, probe)
            else:
                lines.append(
                    "The files are in place. Hermes did not turn the plugin on, "
                    "so tool calls are not checked yet."
                )
                finish = enable_advice(home, document)
    text = "\n".join(lines) + "\n\n"
    report = examine(home, home_reason=home_reason)
    text += render_text(report, verbose=False, color=color)
    if finish:
        # Last, because it is the one step left, and the report has steps of its own.
        why = (
            ", because this Python cannot see Hermes and so cannot ask it to build "
            "the environment that holds Petasos"
            if load_module("hermes_cli.plugins_cmd") is None
            else ""
        )
        text += f"\nThe files are in place. One step is left{why}.\nNext: {finish}\n"
    return InstallResult(text=text, exit_code=max(report.exit_code, int(pending)), report=report)


def _build_command(home: Path, probe: Probe | None) -> str:
    """What makes Hermes build its environment, when this Python cannot ask it to."""
    from petasos.hermes.host import load_module

    if load_module("hermes_cli.plugins_cmd") is None and (probe is None or not probe.ok):
        return rebuild_command(home)
    return refresh_command(home)


def _save_failure(home: Path, exc: OSError) -> InstallResult:
    detail = " ".join(str(exc).splitlines())
    return InstallResult(
        f"The plugin files could not be saved ({detail}). "
        "The plugin was not turned on or rebuilt. "
        f"Retry: {command('hermes install', home=home)}\n",
        2,
    )


def _refresh_build(
    home: Path, wheel: Path, *, source_changed: bool = False
) -> tuple[bool, list[str]]:
    """Admit the saved wheel, verify the next process, then remove older wheels.

    Normal admission must see pending sources before repair can replay the
    recorded graph. Repair is only safe for an unchanged source whose import
    was broken and remains broken after normal admission.
    """
    runtime = runtime_python(home)
    probe = probe_petasos(runtime.python) if runtime is not None else None
    if (
        not source_changed
        and probe is not None
        and probe.ok
        and probe.matches_wheel(wheel) is True
    ):
        _prune(home, wheel)
        return True, ["Hermes already runs the build declared by the plugin directory."]
    again = command("hermes refresh", registered=True, home=home, always_named=True)
    broken = probe is None or not probe.ok
    ok, message = republish()
    messages = [message]
    if ok:
        runtime = runtime_python(home)
        probe = probe_petasos(runtime.python) if runtime is not None else None
        if broken and not source_changed and (probe is None or not probe.ok):
            ok, message = republish(repair=True)
            messages.append(message)
            if ok:
                runtime = runtime_python(home)
                probe = probe_petasos(runtime.python) if runtime is not None else None
        if ok and probe is not None and probe.ok and probe.matches_wheel(wheel) is True:
            _prune(home, wheel)
            messages.append("Hermes loads the new build the next time it starts.")
            return True, messages
        if ok and not (probe is not None and probe.ok and probe.matches_wheel(wheel) is False):
            messages.extend(
                [
                    "Hermes rebuilt its environment, but the check afterwards could not "
                    "confirm that it holds the saved build. All wheel files were kept.",
                    f"Next: {again}",
                ]
            )
            return False, messages
    messages.extend(
        [
            "Hermes did not switch to the saved build. The earlier build is still the one "
            "running. All wheel files were kept.",
            f"Next: {again}",
        ]
    )
    return False, messages


def _effective_selection(home: Path) -> tuple[object, str | None]:
    from petasos.hermes.host import managed_overlay

    document, problem = read_config(home / "config.yaml")
    if problem is not None:
        if problem == "no-reader":
            return None, "This Python cannot read Hermes's config file."
        return None, f"{home / 'config.yaml'} is damaged. Repair it, then run this command again."
    try:
        with use_home(home):
            return managed_overlay(document if isinstance(document, dict) else {}), None
    except Exception:
        return None, "The machine-level plugin selection could not be read."


def _refreshable(home: Path) -> tuple[Path | None, InstallResult | None]:
    """The wheel the plugin directory declares, or why there is nothing to refresh."""
    target = plugin_dir(home)
    wheel = wheel_source(target / "pyproject.toml")
    if not target.is_dir() or wheel is None:
        return None, InstallResult(
            "Nothing was changed. Refresh is for a development plugin directory that "
            "declares a local Petasos wheel. "
            f"Put it in place with {command('hermes install', home=home)}.\n",
            2,
        )
    document, problem = _effective_selection(home)
    if problem is not None:
        return None, InstallResult(f"Nothing was changed. {problem}\n", 2)
    on, off = plugin_lists(document)
    if PLUGIN_ID not in on or PLUGIN_ID in off:
        return None, InstallResult(
            "Nothing was changed. Petasos is not turned on in this profile.\n"
            f"Next: {enable_advice(home, document)}\n",
            2,
        )
    if not wheel.is_file():
        return None, InstallResult(
            f"Nothing was changed. The plugin's declared wheel is missing: {wheel}.\n", 2
        )
    return wheel, None


def refresh_plugin(home: Path, *, home_reason: str, color: bool) -> InstallResult:
    """Rebuild from the installed plugin files without turning the plugin on."""
    from petasos.hermes.host import load_module

    wheel, refusal = _refreshable(home)
    if wheel is None or refusal is not None:
        return refusal or InstallResult("Nothing was changed.\n", 2)
    with use_home(home):
        if load_module("hermes_cli.plugins_cmd") is None:
            runtime = runtime_python(home)
            probe = probe_petasos(runtime.python) if runtime is not None else None
            return InstallResult(
                "Nothing was changed. Hermes is not importable in this Python.\n"
                f"Next: {_build_command(home, probe)}\n",
                2,
            )
        try:
            with change_lock(home):
                # Another change may have finished since the look above. What the
                # directory declares now is what gets built, and nothing older.
                wheel, refusal = _refreshable(home)
                if wheel is None or refusal is not None:
                    return refusal or InstallResult("Nothing was changed.\n", 2)
                ok, lines = _refresh_build(home, wheel)
        except ChangeBlocked as exc:
            again = command("hermes refresh", registered=True, home=home, always_named=True)
            return InstallResult(f"{exc} {again}\n", 2)
    text = "\n".join(lines) + "\n\n"
    report = examine(home, home_reason=home_reason)
    text += render_text(report, verbose=False, color=color)
    return InstallResult(text, 0 if ok else max(1, report.exit_code), report)


def _released(
    home: Path,
    *,
    home_reason: str,
    dry_run: bool,
    run: bool,
    color: bool,
    tell: Callable[[str], None] | None,
) -> InstallResult:
    lines = [
        f"Profile: {home} ({home_reason}).",
        "",
        "This is the released install. Hermes clones the plugin directory and installs",
        "the published Petasos package from a package index into the environment",
        "a new Hermes process runs. It is not the development install.",
        "Hermes picks the new environment up the next time it starts.",
        "",
        released_command(home),
    ]
    if dry_run or not run:
        lines.extend(
            [
                "",
                "Nothing was run. Add --run to ask Hermes to run that command from this Python.",
            ]
        )
        text = "\n".join(lines) + "\n"
        return InstallResult(text=text, exit_code=0, report=None)
    lines = _told(lines, tell)
    try:
        with change_lock(home), use_home(home):
            ok, message = run_released_install(home=home)
    except ChangeBlocked as exc:
        again = command("hermes install --released --run", home=home, always_named=True)
        return InstallResult(f"{exc} {again}\n", 2)
    if ok:
        document, problem = _effective_selection(home)
        on, off = plugin_lists(document)
        if problem is None and (PLUGIN_ID not in on or PLUGIN_ID in off):
            # Hermes's installer succeeds even when its enable step refuses.
            ok = False
            message = (
                "Hermes saved the plugin files but did not turn the plugin on. "
                "The reason is in Hermes's own message above."
            )
    lines.extend(["", message])
    text = "\n".join(lines) + "\n\n"
    report = examine(home, home_reason=home_reason)
    text += render_text(report, verbose=False, color=color)
    code = report.exit_code if ok else 2
    return InstallResult(text=text, exit_code=code, report=report)


def enable_plugin() -> tuple[bool, str]:
    """Turn the plugin on through Hermes. The second value is the sentence to print.

    Hermes's own enable is used. This function does not write ``config.yaml``.
    """
    from petasos.hermes.host import load_module

    module = load_module("hermes_cli.plugins_cmd")
    enable = None
    if module is not None:
        enable = getattr(module, "dashboard_set_agent_plugin_enabled", None)
    if not callable(enable):
        return False, (
            "Hermes is not importable in this Python, so it was not asked to turn the plugin on. "
            "This command does not edit Hermes's config file itself."
        )
    try:
        result = enable(PLUGIN_ID, enabled=True)
    except SystemExit as exc:
        return False, f"Hermes stopped while turning the plugin on (exit {exc.code})."
    except Exception as exc:
        return False, f"Hermes could not turn the plugin on: {exc}"
    if isinstance(result, dict) and result.get("ok") is True:
        if result.get("unchanged") is True:
            return True, "Hermes already had the plugin turned on."
        return True, "Hermes turned the plugin on."
    error = result.get("error") if isinstance(result, dict) else result
    return False, f"Hermes did not turn the plugin on: {error}"


def run_released_install(*, home: Path | None = None) -> tuple[bool, str]:
    """Run Hermes's installer for the published plugin. Nothing is written here."""
    from petasos.hermes.host import load_module

    module = load_module("hermes_cli.plugins_cmd")
    command = getattr(module, "cmd_install", None) if module is not None else None
    if not callable(command):
        return False, (
            "Hermes is not available in this Python, so the installer was not run. "
            f"Run this in your terminal: {released_command(home)}"
        )
    try:
        command(RELEASED_SPEC, enable=True, yes_deps=True)
    except SystemExit as exc:
        if exc.code in (0, None):
            return True, "Hermes finished the install."
        return False, f"Hermes's installer stopped (exit {exc.code})."
    except Exception as exc:
        return False, f"Hermes's installer failed: {exc}"
    return True, "Hermes finished the install."


def dashboard_texts() -> dict[str, str]:
    """The dashboard files for a copy this Petasos wrote.

    Every file in the plugin's dashboard directory is copied. The manifest is
    rendered for this version, so a tab script or a style sheet added beside
    it is included without being named here.
    """
    texts: dict[str, str] = {}
    source = tab_source()
    if source is None:
        raise FileNotFoundError("This copy of Petasos does not carry the tab's files.")
    for path in sorted(source.iterdir(), key=lambda item: item.name):
        if path.is_file() and path.name != "manifest.json":
            texts[path.name] = path.read_text(encoding="utf-8")
    texts["manifest.json"] = render_dashboard_manifest()
    return texts


def _write_tree(target: Path, *, entry: str, wheel: Path) -> bool:
    """Write the plugin files and the dashboard tab. Return True when a byte changed."""
    target.mkdir(parents=True, exist_ok=True)
    changed = _write_if_changed(target / "plugin.yaml", render_manifest())
    changed = _write_if_changed(target / "__init__.py", entry) or changed
    project = target / "pyproject.toml"
    requirement = petasos_requirement(project)
    extras = requirement[0] if requirement is not None else ()
    changed = (
        _write_if_changed(project, render_project(wheel.as_posix(), extras=extras)) or changed
    )
    changed = _copy_dashboard(target / "dashboard") or changed
    return changed


def _copy_dashboard(dest: Path) -> bool:
    dest.mkdir(parents=True, exist_ok=True)
    changed = False
    for name, text in dashboard_texts().items():
        changed = _write_if_changed(dest / name, text) or changed
    return changed


def _write_if_changed(path: Path, text: str) -> bool:
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == text:
                return False
        except (OSError, UnicodeError):
            pass
    atomic_write(path, text.encode("utf-8"))
    return True


def _owned(target: Path) -> tuple[bool, str]:
    """True when the directory is missing or is already Petasos's."""
    if not target.exists():
        return True, ""
    if not target.is_dir():
        return False, f"{target} exists and is not a directory. Nothing was replaced."
    manifest = target / "plugin.yaml"
    if not manifest.exists() and not any(target.iterdir()):
        return True, ""
    if manifest.is_file():
        try:
            text = manifest.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            return False, f"The plugin directory could not be read ({exc}). Nothing was replaced."
        match = _NAME_LINE.search(text)
        name = match.group(1) if match is not None else ""
        if name == PLUGIN_ID:
            return True, ""
        return False, (
            f"{target} belongs to {name or 'another plugin'}, not Petasos. Nothing was replaced."
        )
    return False, (
        f"{target} already has files, and none of them is a Petasos plugin description. "
        "Nothing was replaced."
    )
