"""Write the files ``hermes-plugin/petasos-sdk`` shares with ``hermes-plugin/petasos``.

Hermes installs one directory from git, so the directory for its plugin SDK
needs its own copy of the tab, the README and the manifest. Only its
``__init__.py`` is written by hand. Run ``python -m scripts.write_sdk_plugin``
after changing the other directory. A test fails while they disagree.
"""

from __future__ import annotations

from pathlib import Path

from petasos.hermes.manifest import render_manifest

ROOT = Path(__file__).resolve().parents[1] / "hermes-plugin"
SOURCE = ROOT / "petasos"
TARGET = ROOT / "petasos-sdk"
_OWN = "__init__.py"


def present(directory: Path) -> dict[str, bytes]:
    """Every file in a plugin directory but its entry, by its path inside it."""
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != _OWN and "__pycache__" not in path.parts
    }


def files() -> dict[str, bytes]:
    """The contents each shared file should have."""
    shared = present(SOURCE)
    readme = shared["README.md"].decode().replace("\r\n", "\n")
    return {
        **shared,
        "plugin.yaml": render_manifest(sdk=True).encode(),
        "README.md": readme.replace("hermes-plugin/petasos", "hermes-plugin/petasos-sdk").encode(),
    }


def main() -> int:
    """Write the files and name them. A file the other directory lost goes here too."""
    for name in present(TARGET).keys() - files().keys():
        (TARGET / name).unlink()
    for name, content in files().items():
        path = TARGET / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
