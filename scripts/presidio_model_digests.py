"""Print ``files_sha256`` for each Presidio model release from its published wheel.

Maintainer script, run with network access when a release is added:

    python -m scripts.presidio_model_digests

Each wheel is downloaded from the release's publisher URL into a temporary
folder and its SHA-256 is checked against ``ModelRelease.sha256`` before
anything is read from it. The value printed is the tree digest of the model
folder that setup unpacks from that wheel (see docs/deployment/scanners.md).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from petasos.scanners.model_check import archive_tree_digest
from petasos.scanners.model_store import fetch_verified
from petasos.scanners.presidio_model import RELEASES


def main(argv: list[str] | None = None) -> int:
    """Download, verify and print one ``version files_sha256`` line per release."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "versions", nargs="*", help="model versions to compute (default: every release)"
    )
    args = parser.parse_args(argv)
    wanted = set(args.versions)
    unknown = wanted - {release.version for release in RELEASES}
    if unknown:
        parser.error(f"no release for {', '.join(sorted(unknown))}")
    with tempfile.TemporaryDirectory(prefix="petasos-model-digests-") as folder:
        for release in RELEASES:
            if wanted and release.version not in wanted:
                continue
            archive = Path(folder) / f"en_core_web_lg-{release.version}.whl"
            # Raises HashMismatch unless the bytes are the pinned release.
            fetch_verified(release.url, release.sha256, archive)
            print(release.version, archive_tree_digest(archive, release.prefix), flush=True)
            archive.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
