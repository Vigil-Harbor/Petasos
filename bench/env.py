"""Isolate a bench run from the account Hermes home and inherited settings."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_CACHE = Path(__file__).resolve().parents[1] / ".bench-cache"
_OWNED_THROWAWAYS: list[Path] = []
_CLEANUP_REGISTERED = False


def drop_hermes_variables() -> tuple[str, ...]:
    """Remove every HERMES_* variable and return the names that were set.

    Values are never returned or printed. A machine with Hermes installed can
    export HERMES_HOME to every shell; that home is not part of this bench.
    """
    names = tuple(sorted(key for key in os.environ if key.upper().startswith("HERMES_")))
    for name in names:
        del os.environ[name]
    return names


def drop_live_hermes_bin_from_path() -> None:
    """Take every Hermes ``bin`` folder off PATH.

    Stop if ``uv`` or ``hermes`` still resolves there.

    A Hermes install can put its own ``uv`` and ``hermes`` first on PATH.
    A bench run must not start them. The check names no path.
    """
    kept: list[str] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and not _is_hermes_bin(entry):
            kept.append(entry)
    os.environ["PATH"] = os.pathsep.join(kept)
    for name in ("uv", "hermes"):
        found = shutil.which(name)
        if found is not None and _is_hermes_bin(str(Path(found).parent)):
            raise RuntimeError(f"{name} still resolves inside a Hermes bin folder")


def hermes_env_record(dropped: tuple[str, ...]) -> str:
    """Describe the Hermes environment of this run without values."""
    if not dropped:
        return "none set"
    return "dropped before the run: " + ", ".join(dropped)


def isolate_bench_home(*, home: Path | None = None) -> tuple[tuple[str, ...], Path]:
    """Point the account folders at one empty throwaway and drop HERMES_*.

    Unsetting HERMES_HOME is not enough: with no home handed in, Petasos
    resolves the Hermes root from LOCALAPPDATA on Windows and from HOME
    elsewhere. Model caches are pinned to this worktree before those folders
    move, so a PromptGuard or Presidio run still finds the snapshot it was
    given. The Hugging Face cache is never the account's own.
    A throwaway created here is removed when the run ends.
    """
    dropped = drop_hermes_variables()
    drop_live_hermes_bin_from_path()
    _pin_model_caches()
    owned = home is None
    throwaway = home if home is not None else Path(tempfile.mkdtemp(prefix="petasos-bench-home-"))
    if owned:
        _remember_owned_throwaway(throwaway)
    throwaway.mkdir(parents=True, exist_ok=True)
    local = throwaway / "AppData" / "Local"
    roaming = throwaway / "AppData" / "Roaming"
    local.mkdir(parents=True, exist_ok=True)
    roaming.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(throwaway)
    os.environ["USERPROFILE"] = str(throwaway)
    os.environ["LOCALAPPDATA"] = str(local)
    os.environ["APPDATA"] = str(roaming)
    assert_hermes_root_inside(throwaway)
    return dropped, throwaway


def assert_hermes_root_inside(throwaway: Path) -> None:
    """Stop if the Hermes root, or the account home, sits outside the throwaway."""
    base = throwaway.resolve()
    account = Path.home().resolve()
    if not _is_inside(account, base):
        raise RuntimeError("account home resolved outside the throwaway")
    try:
        from petasos.hermes.home import hermes_root
    except ImportError:
        return
    root = hermes_root().resolve()
    if not _is_inside(root, base):
        raise RuntimeError("Hermes root resolved outside the throwaway")


def remove_owned_throwaways() -> None:
    """Delete throwaway homes this process created. Safe to call more than once."""
    while _OWNED_THROWAWAYS:
        path = _OWNED_THROWAWAYS.pop()
        shutil.rmtree(path, ignore_errors=True)


def _remember_owned_throwaway(path: Path) -> None:
    global _CLEANUP_REGISTERED
    _OWNED_THROWAWAYS.append(path)
    if not _CLEANUP_REGISTERED:
        atexit.register(remove_owned_throwaways)
        _CLEANUP_REGISTERED = True


def _pin_model_caches() -> None:
    """Keep model files on this worktree cache, never the account's own home."""
    os.environ["PETASOS_MODEL_DIR"] = str(_CACHE / "models")
    os.environ["HF_HOME"] = str(_CACHE / "huggingface")
    os.environ["HF_HUB_CACHE"] = str(_CACHE / "huggingface" / "hub")


def _is_inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _is_hermes_bin(entry: str) -> bool:
    try:
        path = Path(entry).resolve()
    except OSError:
        path = Path(entry)
    return path.name.lower() == "bin" and path.parent.name.lower() == "hermes"
