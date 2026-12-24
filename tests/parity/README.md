# Parity oracle

This directory is a replayable record of today's syntactic verdicts. The
redesign replaces `PetasosConfig`, the five built-in profiles and the
scanner bootstrap. Those replacements are checked by replaying this corpus
through `adapter.py` and diffing the result against `verdicts.json`, with the
deliberate changes listed in `differences.json`.

`adapter.py` is the only file here that imports Petasos. A cutover
re-points that file at the new interfaces and leaves the corpus and the
recorded verdicts untouched.

The record is syntactic only. Every case runs on the zero-dependency
`MinimalScanner` under default config, once for each built-in profile
(`general`, `code_generation`, `research`, `customer_service`, `admin`)
and once with no profile. `plugin:admin` and `plugin:research` bind that
profile to the pipeline and construct the guard without one, which is what
the reference plugin does. The other built-ins leave the guard's profile
inputs empty, so a separate plugin label would repeat the bare profile.
Single-shot cases use a fresh session. Session cases pin escalation by the
tier after each step, not by the score, because the score decays with
wall-clock time. The sequences are sized so a gap of a few seconds between
steps stays in the same tier.

`verdicts.json` stores each case on one line. The stored verdict is the one
shared by the most profiles. `base` names a profile that has it. `differs`
holds only the profiles that do not. A diff of the file is one case, and the
profile names in that line are the ones whose verdict changed.

## Platforms

The record was made on macOS, where `/tmp` is a link to `/private/tmp`.
Thirteen tool cases name the parity config file in free text as
`/tmp/petasos-parity-home/config.yaml`. On macOS the guard owns the resolved
path, so that text is not recognised and the record says nothing was
reported. Where `/tmp` is a real directory, as on Linux, the same text is the
owned path and a `petasos.selfmod.config_ref` finding is reported.
`test_parity.py` names those thirteen cases and expects that finding on such
a platform. Every other verdict is compared as recorded on every platform.
`verdicts.json` is not changed for this.

## The record is frozen

`verdicts.json` is the file that was written before the redesign, and a test
holds its digest. Nothing in the tree writes it. It was re-recorded once
during the redesign; that file has been replaced by the original.

A deliberate behaviour change is a row in `differences.json`, in the change
that produces it. A row names the kind, profile and case, the field that
changed with the recorded value and the new one, and a reason from the list at
the top of the file. A session change also gives its `step`, counted from 0. A
text change gives its direction as the `step`. A tool case has one verdict, so
its change has no `step`. A difference that is not listed fails. A listed
one that no longer happens fails too. Do not add a row to make a failing
replay pass.

`harvest.py` rebuilds `corpus.json` from the test suites and the checked-in
corpora. It is not part of a normal test run. Changing the corpus is a
separate decision, and a new case cannot be added to the frozen record.
