# Deployment hardening

Petasos checks tool calls and what tools return, and it misses some attacks. It cannot contain an agent that has unrestricted access to the operating system or network. What the agent's account can reach decides the worst that can happen, so limit that first.

## Before unattended work

When nobody is there to answer, a call that needs a person is refused. The agent may stop short of finishing its work.

1. Check every profile that will run. `hermes petasos doctor` checks the one Hermes is using, and `hermes -p NAME petasos doctor` checks another. The first line should say "Protected". If Hermes says `petasos` is not a command, that profile has no working Petasos: a new profile does not get it from the others.
2. Refuse changes to the agent's own protection: `hermes petasos config set tools.self_change never`.
3. Choose the job and [strictness](../usage/jobs-and-strictness.md) for the work: `hermes petasos config set level strict` stops a conversation soonest.
4. Decide who approves terminal commands. Under Hermes's default `smart` setting a model can approve a flagged command with nobody there. `hermes config set approvals.mode manual` leaves those to a person.
5. Restart anything already running, then run doctor again. A report describes the install and the current check, and does not prove what a running process has loaded.

Then limit what the agent can reach:

- Review [jobs and strictness](../usage/jobs-and-strictness.md), overrides and [scanner setup](../usage/scanners.md). Verify model availability instead of assuming installed packages provide working checks.
- Review [guardrail integrity](../usage/guardrail-integrity.md). It says which changes Petasos can miss, and what a pin fixes and leaves open.
- Keep every profile's settings, secrets, plugin files and Python environment out of the agent's writable scope. A relaxed setting staged in another profile can take effect when that profile is used.
- Run the agent in its own account or container, holding only the files and credentials this work needs. Restrict network destinations separately from tool classification.
- Protect the dashboard's authenticated session from the agent's shell and HTTP tools. Loopback alone does not separate processes in the same account.

## Data and evidence

Petasos scans tool calls and tool results. It does not intercept model requests or every possible network path. For sensitive source data, review [egress limits](banking-egress.md) and choose where inference runs.

Set secrets through Hermes's plugin secret fields or its profile env-file mechanism; see [credentials](credentials.md). A signature can show that a record was not altered under the signing key. It does not encrypt the record, prove that no entry was deleted, or protect against a writer holding the key. Protect the event spool and its rotated sibling with permissions and retention controls.

Try it uses a private trial and does not run a tool or change a conversation's risk. Use it for representative inputs, then verify the intended host workflow separately. The [host evidence](../architecture/hermes-host-facts.md) states what was exercised and what remains unverified; no live gateway or kanban-worker proof is claimed.
