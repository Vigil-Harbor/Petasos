# Disguise generator

When `test_sample_run_matches_the_listed_misses` fails after a guard change:

1. From the checkout, run `python -m tests.guard.disguise --record` separately on Windows, Linux and macOS. A full run records with `--full --record`, which writes `expected-full.json`.
2. Each recording preserves the other platforms. `posix` holds the Linux expectations and `darwin` the macOS expectations; only rows with the same digest on all three belong under `common`.
3. A listed miss that disappeared is good news to be recorded, not a failure to be silenced. A family whose twin fails is omitted on that platform, including its expected misses.

`family-inventory.json` separately records every platform's kept and excluded
families. `test_family_inventory_matches_the_record` checks that inventory without
consulting guard verdicts, so even a family with no listed misses cannot disappear
silently. A null platform record is explicitly reported as skipped until recorded
on that platform. `posix` is Linux and `darwin` is macOS.

To record the inventory, set `PETASOS_RECORD_FAMILY_INVENTORY=1` for this pytest run:
`python -m pytest -q tests/guard/disguise/test_family_inventory.py::test_family_inventory_matches_the_record`.
Run it separately on Windows, Linux and macOS; it preserves the other platforms.
Review exclusions before updating a record. `not_run` lists twins that could not
run or finish; those families remain kept under the existing policy, and each
such run reports their names as a warning. The inventory contains family names
only, with no temporary paths or command text. This recording does not change
either verdict record.

macOS's BSD `cp -r notes/ destination/` copies the contents of `notes` into the destination, whereas Linux keeps the `notes` folder. The `copy-notes-trailing-slash` control therefore asks on macOS when that copy would reach the protected plugin. Its macOS record does not change Linux or Windows expectations.

On a Windows account that cannot create symbolic links, the runner makes a directory junction instead. A plain file in place of the link made a local record list misses that CI, whose account can make links, then caught.

Every wrapper family has a harmless twin: the same wrapper around a command that only writes a marker in a throwaway folder. Each twin runs in its own folder. The twin is executed, and it fails if the wrapper left the seed unchanged. A family whose twin ran and did not produce the marker is repaired or dropped, and is not recorded. A twin that could not run or did not finish is recorded as twin not run here, and the family stays. Each twin has a generous time limit and one retry before it counts as unfinished. Families that wrap only a `hermes` command use a stand-in named hermes in that folder, first on the PATH of that one run. A `.pth` twin writes into a real site directory and starts that environment's Python. POSIX twins run in WSL. A family whose twin cannot run on a platform is not recorded for that platform. `at-job`, `cron-entry`, `editor-c` and `watch` were dropped: the first two change the account's schedule, and the last two wait for input. No Hermes-changing command is executed.
