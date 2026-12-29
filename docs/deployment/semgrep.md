# Semgrep in a library application

Semgrep checks code without executing the submitted source. Hermes cannot run it because its adapter does not own the engine lifecycle. Do not create an unowned engine in a Hermes plugin to bypass that refusal.

## Own the engine

A library application installs the adapter extra named in the [scanner reference](../reference/scanners.md), separately provisions the engine, and supplies its absolute path and trusted digest. The adapter does not discover an engine through PATH or download it. Protect the engine and its configured digest from the agent.

Use `SemgrepLifecycleOwner` from `petasos.scanners.semgrep` as an asynchronous context manager. Pass the owner to `SemgrepScanner`, or to registry composition through `BuildContext(semgrep_lifecycle=owner)`. Keep it alive while scans use it and close it at application shutdown. Inspect cleanup failures instead of treating an expired deadline as proof that children stopped.

The [settings reference](../reference/settings.md) gives configuration bounds and restart requirements. The [engine pins](../../scripts/semgrep_engine_pins.json) record the validated engine identities. Findings and incomplete coverage remain subject to the pipeline's policy; a syntactic scan is not evidence of complete Semgrep coverage.

## Without an owner

Semgrep set to `on` or `auto` with no owner does not start, and does not quietly drop out either. It stays in the list of scanners and every scan reports `semgrep.host_lifecycle_unavailable`. The failure setting then decides, as it does for any scanner that cannot run: `degraded` and `closed` block the text, `open` lets it through with the error in the result. Pass an owner, or set `scanners.semgrep.enabled` to `off`.

## What the rules look for

The packaged rules are local, small and MIT licensed. In Python they report `eval` and `exec`, shell commands through `os`, `subprocess` and `asyncio`, unsafe `pickle`, `dill` and `jsonpickle` loading, and YAML loaded with `Loader` or `UnsafeLoader`, or with their C versions `CLoader` and `CUnsafeLoader`. In JavaScript and TypeScript they report `eval`, `new Function`, and `exec` or `execSync` from `child_process`. The module can come from `require`, `import` or an awaited `import()`, as a whole, by name or renamed.

They follow imports and plain renames, not indirection. A function fetched with `getattr`, assigned to another variable or looked up by a computed name is not reported. Nor is a dynamic `import()` whose result is handled in `.then`, awaited later or read through `default`. `FullLoader` and `CFullLoader` are not reported either. Since PyYAML 5.4 they refuse a document that asks for a call, but it can still make them look up a name in a module that is already imported. Older versions could be made to build objects.

On 2026-12-23 the rules flagged 29 of 1,467 ordinary Python, JavaScript and TypeScript files, drawn from the Python standard library and published packages, three of them chosen because they run commands. Most of those findings were code run from a string. A finding says what the code does, not that it is harmful. It has medium severity, so it does not block by itself, but it adds to the conversation's risk.

## Read the evidence

The [component evidence](../acceptance/semgrep/README.md) records bounded native runs and their limits. Those measurements do not qualify a different machine or establish a live Hermes integration. See [scanner setup](../usage/scanners.md) for the available Hermes checks and [library use](../usage/library.md) for the application boundary.
