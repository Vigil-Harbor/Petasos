# Disguise generator

When `test_sample_run_matches_the_listed_misses` fails after a guard change:

1. On Windows, from the checkout: `python -m tests.guard.disguise --record`
2. On POSIX, in WSL through `~/petasos-push/heavy`: the same command. A full run records with `--full --record`, which writes `expected-full.json`.
3. A listed miss that disappeared is good news to be recorded, not a failure to be silenced.

On a Windows account that cannot create symbolic links, the runner makes a directory junction instead. A plain file in place of the link made a local record list misses that CI, whose account can make links, then caught.

Every wrapper family has a harmless twin: the same wrapper around a command that only writes a marker in a throwaway folder. Each twin runs in its own folder. The twin is executed, and it fails if the wrapper left the seed unchanged. A family whose twin ran and did not produce the marker is repaired or dropped, and is not recorded. A twin that could not run or did not finish is recorded as twin not run here, and the family stays. Each twin has a generous time limit and one retry before it counts as unfinished. Families that wrap only a `hermes` command use a stand-in named hermes in that folder, first on the PATH of that one run. A `.pth` twin writes into a real site directory and starts that environment's Python. POSIX twins run in WSL. A family whose twin cannot run on a platform is not recorded for that platform. `at-job`, `cron-entry`, `editor-c` and `watch` were dropped: the first two change the account's schedule, and the last two wait for input. No Hermes-changing command is executed.
