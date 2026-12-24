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
_COPIED = (
    "pyproject.toml",
    "dashboard/index.js",
    "dashboard/manifest.json",
    "dashboard/plugin_api.py",
)


def files() -> dict[str, bytes]:
    """The contents each shared file should have."""
    manifest = (SOURCE / "plugin.yaml").read_text(encoding="utf-8")
    # Hermes compares the hooks of an SDK plugin with its own sorted list.
    hooks, ordered = (
        "".join(f"  - {name}\n" for name in names) for names in (HOOKS, sorted(HOOKS))
    )
    readme = (SOURCE / "README.md").read_text(encoding="utf-8")
    return {
        **{name: (SOURCE / name).read_bytes() for name in _COPIED},
        "plugin.yaml": manifest.replace(MIN_HERMES, SDK_HERMES).replace(hooks, ordered).encode(),
        "README.md": readme.replace("hermes-plugin/petasos", "hermes-plugin/petasos-sdk").encode(),
    }


def main() -> int:
    """Write the files and name them."""
    for name, content in files().items():
        path = TARGET / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
