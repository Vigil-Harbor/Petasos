# Disguise generator

When `test_sample_run_matches_the_listed_misses` fails after a guard change:

1. On Windows, from the checkout: `python -m tests.guard.disguise --record`
2. On POSIX, in WSL through `~/petasos-push/heavy`: the same command. A full run records with `--full --record`, which writes `expected-full.json`.
3. A listed miss that disappeared is good news to be recorded, not a failure to be silenced.
