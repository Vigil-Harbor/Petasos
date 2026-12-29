"""Download the pinned public corpora into the worktree cache and check hashes."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

from bench.env import isolate_bench_home

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".bench-cache" / "corpora"
MANIFEST = Path(__file__).resolve().parent / "corpora.json"
USER_AGENT = "petasos-bench/0 (public corpus fetch)"


def load_manifest() -> dict[str, Any]:
    """Read the pinned corpus list."""
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "sources" not in data:
        raise ValueError("corpora.json must be an object with a sources list")
    return data


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path) -> None:
    """Fetch one URL to dest, replacing any previous file."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(request, timeout=120) as response, tmp.open("wb") as out:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dest)


def ensure_source(source: dict[str, Any], *, write_missing_hash: bool) -> str:
    """Download a source if needed and verify its checksum.

    Returns the SHA-256 of the file on disk.
    """
    filename = str(source["filename"])
    expected = str(source.get("sha256") or "")
    dest = CACHE / filename
    if not dest.is_file():
        download(str(source["url"]), dest)
    actual = sha256_file(dest)
    if expected and actual != expected:
        raise ValueError(f"{filename}: checksum {actual} does not match pinned {expected}")
    if not expected and not write_missing_hash:
        raise ValueError(f"{filename}: corpora.json has no sha256 yet")
    return actual


def fetch_all(*, write_missing_hash: bool = False) -> dict[str, str]:
    """Fetch every pinned source, one download at a time.

    Optionally record hashes that were empty.
    """
    manifest = load_manifest()
    hashes: dict[str, str] = {}
    changed = False
    for source in manifest["sources"]:
        actual = ensure_source(source, write_missing_hash=write_missing_hash)
        hashes[str(source["id"])] = actual
        if write_missing_hash and not source.get("sha256"):
            source["sha256"] = actual
            changed = True
        print(f"{source['id']}: {actual}")
    if changed:
        MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return hashes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-missing-hash",
        action="store_true",
        help="fill empty sha256 fields after the first download",
    )
    args = parser.parse_args(argv)
    dropped, _home = isolate_bench_home()
    if dropped:
        print("dropped HERMES_* variables: " + ", ".join(dropped), flush=True)
    try:
        fetch_all(write_missing_hash=args.write_missing_hash)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"fetch failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
