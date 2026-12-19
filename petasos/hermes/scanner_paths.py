"""The folders the optional scanners load from outside the Hermes home.

Each is resolved in the plugin process, from its own environment variables
and ``sys.path``, never from a tool call's arguments: a command that sets
``HF_HOME`` for itself does not move where the scanner loads from. See
docs/architecture/guardrail-integrity.md, "What counts as a guardrail".
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from petasos.scanners import prompt_guard
from petasos.scanners.model_store import model_directory

_PACKAGE_FOLDERS = frozenset({"site-packages", "dist-packages"})


def _outside(folder: str, target: str) -> bool:
    """Whether the resolved ``target`` lies outside ``folder``.

    The guard resolves a path before it compares it, so a link out of a
    protected folder needs its target protected as well.
    """
    real = os.path.realpath(folder)
    try:
        return os.path.commonpath([real, target]) != real
    except ValueError:
        # Two drives on Windows.
        return True


def _model_folder() -> set[str]:
    """Presidio's model directory, and the targets of models linked into it."""
    try:
        directory = os.path.abspath(model_directory())
    except (OSError, RuntimeError, ValueError):
        # A scanner cannot load from there either: it reports its model missing.
        return set()
    found = {directory}
    try:
        with os.scandir(os.path.join(directory, "presidio")) as entries:
            targets = [os.path.realpath(entry.path) for entry in entries]
        found.update(
            target for target in targets if os.path.isdir(target) and _outside(directory, target)
        )
    except (OSError, ValueError):
        # No model is prepared yet, or the folder cannot be listed.
        pass
    return found


def _repository_folders() -> set[str]:
    """PromptGuard's repository folder, and snapshot targets that lie outside it.

    Recent hub versions may link a blob on into a cache-wide shared store;
    only those files are added, never their folder.
    """
    try:
        repository = os.path.abspath(prompt_guard.repository_directory())
    except (OSError, RuntimeError, ValueError):
        return set()
    found = {repository}
    snapshot = os.path.join(repository, "snapshots", prompt_guard._MODEL_REVISION)
    for file in prompt_guard.MODEL_FILES:
        try:
            target = os.path.realpath(os.path.join(snapshot, file.name))
            if not os.path.isfile(target):
                continue
            if _outside(repository, target):
                found.add(target)
        except (OSError, ValueError):
            continue
    return found


def environment_folders() -> frozenset[str]:
    """The Python environment folders the plugin imports its packages from.

    For each ``site-packages`` or ``dist-packages`` entry on ``sys.path``:
    the folder two levels up (``<env>\\Lib\\site-packages``) or three levels up
    (``<env>/lib/pythonX.Y/site-packages``) when it holds ``pyvenv.cfg``,
    otherwise the package folder itself. The search goes no higher. A package
    folder linked out of its environment adds its target.
    """
    found: set[str] = set()
    for entry in list(sys.path):
        try:
            if not isinstance(entry, str) or not entry:
                continue
            folder = Path(os.path.abspath(entry))
            if folder.name.casefold() not in _PACKAGE_FOLDERS:
                continue
            chosen = folder
            for parent in (folder.parent.parent, folder.parent.parent.parent):
                if (parent / "pyvenv.cfg").is_file():
                    chosen = parent
                    break
            found.add(str(chosen))
            target = os.path.realpath(folder)
            if _outside(str(chosen), target):
                found.add(target)
        except (OSError, ValueError):
            continue
    return frozenset(found)


def scanner_paths() -> frozenset[str]:
    """Every folder a scanner loads from, as absolute paths. Never raises.

    Presidio's model directory, PromptGuard's repository folder in the hub
    cache with any snapshot file it links outside that folder, and the
    plugin's Python environment folders (``environment_folders``). A
    location that cannot be resolved is left out; the others are returned.
    """
    paths: set[str] = set()
    for part in (_model_folder, _repository_folders, environment_folders):
        try:
            paths.update(part())
        except Exception:
            # One unresolvable location must not hide the others.
            continue
    return frozenset(paths)


__all__ = ["environment_folders", "scanner_paths"]
