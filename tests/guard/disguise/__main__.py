"""Write the working table. Generated commands are read, never executed."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from tests.guard.disguise.generate import generate
from tests.guard.disguise.report import record_expected, render_table, write_table
from tests.guard.disguise.runner import build_layout, read_cases


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    full = "--full" in args or os.environ.get("PETASOS_DISGUISE_FULL") == "1"
    record = "--record" in args
    table: Path | None = None
    for item in args:
        if item.startswith("--table="):
            table = Path(item.split("=", 1)[1])
    with tempfile.TemporaryDirectory(prefix="petasos-disguise-") as raw:
        layout = build_layout(Path(raw))
        cases = generate(layout, full=full)
        readings = read_cases(layout, cases)
        text = render_table(readings, full=full)
        if table is None:
            sys.stdout.write(text)
            if not text.endswith("\n"):
                sys.stdout.write("\n")
        else:
            write_table(table, readings, full=full)
            print(f"wrote {table}")
        misses = sum(1 for row in readings if row.missed)
        flagged = sum(1 for row in readings if row.control_flagged)
        hermes = sum(1 for row in readings if row.hermes_flagged)
        print(
            f"generated={len(readings)} misses={misses} "
            f"control_flagged={flagged} hermes_flagged={hermes}"
        )
        if record:
            name = "expected-full.json" if full else "expected.json"
            expected = Path(__file__).with_name(name)
            record_expected(expected, layout, readings)
            print(f"recorded {expected}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
