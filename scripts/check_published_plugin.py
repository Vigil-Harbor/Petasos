"""Check that the package index serves a petasos this plugin directory can load.

Hermes installs the plugin directory from this repository and the petasos
package from the index. The two can disagree while every test here passes,
because the tests run the checkout. Run this file in an empty environment:
it installs what the plugin asks for and imports what the plugin imports.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

_PLUGIN = Path(__file__).resolve().parents[1] / "hermes-plugin" / "petasos"
_PROBE = (
    "import petasos\n"
    "print('petasos', petasos.__version__, 'from', petasos.__file__)\n"
    "import petasos.hermes.plugin\n"
    "import petasos.hermes.dashboard\n"
)


def main() -> int:
    """Install the plugin's requirement and import the parts the plugin uses."""
    project = tomllib.loads((_PLUGIN / "pyproject.toml").read_text(encoding="utf-8"))
    wanted = project["project"]["dependencies"]
    # Hermes supplies FastAPI, which the tab's API imports.
    pip = [sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir", "fastapi"]
    if subprocess.run([*pip, *wanted], check=False).returncode != 0:
        print(f"The index has no package for {wanted}.", file=sys.stderr)
        return 1
    # Isolated, so the checkout cannot stand in for the installed package.
    if subprocess.run([sys.executable, "-I", "-c", _PROBE], check=False).returncode != 0:
        print(f"The package the index serves for {wanted} cannot run the plugin.", file=sys.stderr)
        return 1
    print("The published package can run the plugin.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
