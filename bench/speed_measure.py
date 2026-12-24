"""Time the installed MinimalScanner. This file imports Petasos, not the bench."""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

MILLION = 1_000_000
_CACHE = Path(__file__).resolve().parents[1] / ".bench-cache"


def _isolate_account_home() -> None:
    """Keep a 0.5.0 measure process off the account Hermes folder.

    This file cannot import the bench package: the baseline interpreter has
    only the published wheel. The parent already isolates; this repeats it
    so a direct run is safe too.
    """
    for name in tuple(key for key in os.environ if key.upper().startswith("HERMES_")):
        del os.environ[name]
    kept: list[str] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        try:
            folder = Path(entry).resolve()
        except OSError:
            folder = Path(entry)
        if folder.name.lower() == "bin" and folder.parent.name.lower() == "hermes":
            continue
        kept.append(entry)
    os.environ["PATH"] = os.pathsep.join(kept)
    for tool in ("uv", "hermes"):
        found = shutil.which(tool)
        if found is None:
            continue
        parent = Path(found).resolve().parent
        if parent.name.lower() == "bin" and parent.parent.name.lower() == "hermes":
            raise RuntimeError(f"{tool} still resolves inside a Hermes bin folder")
    os.environ["PETASOS_MODEL_DIR"] = str(_CACHE / "models")
    os.environ["HF_HOME"] = str(_CACHE / "huggingface")
    os.environ["HF_HUB_CACHE"] = str(_CACHE / "huggingface" / "hub")
    throwaway = Path(tempfile.mkdtemp(prefix="petasos-bench-home-"))
    atexit.register(shutil.rmtree, throwaway, True)
    local = throwaway / "AppData" / "Local"
    roaming = throwaway / "AppData" / "Roaming"
    local.mkdir(parents=True, exist_ok=True)
    roaming.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(throwaway)
    os.environ["USERPROFILE"] = str(throwaway)
    os.environ["LOCALAPPDATA"] = str(local)
    os.environ["APPDATA"] = str(roaming)
    account = Path.home().resolve()
    base = throwaway.resolve()
    if account != base and base not in account.parents:
        raise RuntimeError("account home resolved outside the throwaway")
    try:
        from petasos.hermes.home import hermes_root
    except ImportError:
        return
    root = hermes_root().resolve()
    if root != base and base not in root.parents:
        raise RuntimeError("Hermes root resolved outside the throwaway")


def ms_per_million(elapsed_ms: float, characters: int) -> float:
    if characters <= 0:
        raise ValueError("character count must be positive")
    return elapsed_ms * MILLION / characters


async def measure(path: Path) -> dict[str, Any]:
    from petasos.scanners.minimal import MinimalScanner

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not payload:
        raise ValueError("ordinary text file is empty")
    scanner = MinimalScanner()
    first = payload[0]
    if not isinstance(first, dict) or not isinstance(first.get("text"), str):
        raise ValueError("ordinary text row is missing text")
    await scanner.scan(first["text"], direction="inbound", session_id="speed-warmup")
    characters = 0
    started = time.perf_counter()
    for index, row in enumerate(payload):
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise ValueError("ordinary text row is missing text")
        text = row["text"]
        characters += len(text)
        result = await scanner.scan(text, direction="inbound", session_id=f"speed-{index}")
        if result.error:
            raise ValueError(f"minimal scanner error on ordinary item {index}")
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    import petasos

    return {
        "petasos_file": str(Path(petasos.__file__).resolve()),
        "items": len(payload),
        "characters": characters,
        "elapsed_ms": round(elapsed_ms, 3),
        "ms_per_million": round(ms_per_million(elapsed_ms, characters), 3),
    }


def main(argv: list[str] | None = None) -> int:
    _isolate_account_home()
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: speed_measure.py TEXTS.json", file=sys.stderr)
        return 2
    try:
        print(json.dumps(asyncio.run(measure(Path(args[0]))), indent=2))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"speed measure failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
