"""Write the files ``hermes-plugin/petasos-sdk`` shares with ``hermes-plugin/petasos``.

Hermes installs one directory from git, so the directory for its plugin SDK
needs its own copy of the tab, the README and the manifest. Only its
``__init__.py`` is written by hand. Run ``python -m scripts.write_sdk_plugin``
after changing the other directory. A test fails while they disagree.
"""

from __future__ import annotations

from pathlib import Path

from petasos.hermes.manifest import MIN_HERMES
from petasos.hermes.plugin import HOOKS

ROOT = Path(__file__).resolve().parents[1] / "hermes-plugin"
SOURCE = ROOT / "petasos"
TARGET = ROOT / "petasos-sdk"
# The first Hermes with the public plugin SDK.
SDK_HERMES = ">=1.1.0"
_ONE_QUESTION = "so you are not asked twice.\n"
# Hermes asks older plugins before SDK ones and shows the first question only.
_ANOTHER_ASKS = """
When a second plugin that checks commands, such as Tirith, asks about the same call, \
Hermes shows only that plugin's question. Petasos's own question is not shown, so your \
answer covers both. If you allow it for the session, later calls that plugin would ask \
about also run without Petasos's question. A call Petasos refuses is still refused.

A change to Petasos's or Hermes's own guardrails, a command Petasos cannot read, and one that \
sends a key or credential file to another machine still need a yes to Petasos's own \
question. When Hermes shows the other plugin's question instead, Petasos refuses that \
call, whatever you answered.
"""


def present(directory: Path) -> dict[str, bytes]:
    """Every file in a plugin directory but its entry, by its path inside it."""
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path != directory / "__init__.py" and "__pycache__" not in path.parts
    }


def files() -> dict[str, bytes]:
    """The contents each shared file should have."""
    shared = present(SOURCE)
    manifest = shared["plugin.yaml"].decode().replace("\r\n", "\n")
    # Hermes compares the hooks of an SDK plugin with its own sorted list.
    hooks, ordered = (
        "".join(f"  - {name}\n" for name in names) for names in (HOOKS, sorted(HOOKS))
    )
    ordered += "provides_middleware:\n  - tool_execution\n"
    readme = shared["README.md"].decode().replace("\r\n", "\n")
    readme = readme.replace(_ONE_QUESTION, _ONE_QUESTION + _ANOTHER_ASKS)
    return {
        **shared,
        "plugin.yaml": manifest.replace(MIN_HERMES, SDK_HERMES).replace(hooks, ordered).encode(),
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
