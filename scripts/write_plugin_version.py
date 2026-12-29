"""Write the Hermes plugin's version files from ``petasos.__version__``.

A release changes the version in ``petasos/__init__.py`` and runs
``python -m scripts.write_plugin_version``. The plugin's manifest, its package
requirement and the tab's manifest follow. A test fails while they disagree.
"""

from __future__ import annotations

from petasos.hermes.dashboard.manifest import write_dashboard_manifest
from petasos.hermes.manifest import write_manifest, write_plugin_project


def main() -> int:
    """Write the three files and name them."""
    for path in (write_manifest(), write_plugin_project(), write_dashboard_manifest()):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
