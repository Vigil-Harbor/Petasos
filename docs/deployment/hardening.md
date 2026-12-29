# Deployment hardening

Petasos checks tool calls and what tools return, and it misses some attacks. It cannot contain an agent that has unrestricted access to the operating system or network. What the agent's account can reach decides the worst that can happen, so limit that first.

## Before unattended work

When nobody is there to answer, a call that needs a person is refused. The agent may stop short of finishing its work.

Settings belong to one Hermes profile. Without `-p`, a command changes the profile Hermes is using now, which may not be the one that will run overnight, and doctor can say "Protected" for a profile that kept its old, looser settings. In every command below, replace `NAME` with the profile that will run (`default` for the one Hermes starts with), and repeat the steps for each of them.

1. Check the profile. The first line should say "Protected". The `Home:` line under it names the profile it read. If Hermes says `petasos` is not a command, that profile has no working Petasos: a new profile does not get it from the others.

   ```bash
   hermes -p NAME petasos doctor
   ```

2. Refuse changes to the agent's own protection.

   ```bash
   hermes -p NAME petasos config set tools.self_change never
   ```

3. Choose the job and [strictness](../usage/jobs-and-strictness.md) for the work. `strict` stops a conversation soonest.

   ```bash
   hermes -p NAME petasos config set level strict
   ```

4. Decide what happens to the terminal commands Hermes flags. In a chat you started and walked away from, Hermes's default `smart` setting lets a model approve one. That includes a command that sends a key file, such as `curl -d @.env`, even Hermes's own `.env`. `manual` leaves it to a person, and nobody answering means no.

   ```bash
   hermes -p NAME config set approvals.mode manual
   ```

   That setting does not decide for work that starts without you. Each kind has its own, and all three are `deny` unless someone changed them. On `approve`, Hermes runs a flagged command without asking anyone, even with `approvals.mode` on `manual`. (We read this in the source of Hermes 0.23.1 and 1.0.7, and have not run a scheduled job to confirm it.)

   ```bash
   hermes -p NAME config set approvals.cron_mode deny
   hermes -p NAME config set approvals.single_query_mode deny
   hermes -p NAME config set approvals.unattended_mode deny
   ```

   `cron_mode` is for scheduled jobs, `single_query_mode` for `hermes chat -q`, and `unattended_mode` for webhooks, the API server and turns Hermes starts by itself.

   A "yes, for this session" you gave to a change of the agent's protection covers turns you are there for. Petasos cannot always tell. Until your answer runs out, it also covers:

   - on Hermes 0.23.x, a turn Hermes starts by itself in that chat, for example when a background command ends, and a turn of a `/loop` running in a messaging chat. On Hermes 1.0.7 and 1.1.0 Petasos refuses the change in both.
   - on every version, a turn of a `/loop` you started in the terminal, the desktop app or the dashboard, and a turn in which the agent goes on with a `/goal` by itself. Hermes does not tell Petasos that you did not type these. (We read this in the source of Hermes 1.1.0 and have not run it.)

   Step 2 closes this on every version.
5. Restart anything already running, then run doctor for the profile again. A report describes the install and the current check, and does not prove what a running process has loaded.

Then limit who can reach the agent and what it can reach:

- Let only people you trust message the agent. Petasos does not check chat messages, so an attack sent to the agent in a conversation reaches it unchecked.
- Review [jobs and strictness](../usage/jobs-and-strictness.md), overrides and [scanner setup](../usage/scanners.md). Verify model availability instead of assuming installed packages provide working checks.
- Review [guardrail integrity](../usage/guardrail-integrity.md). It says which changes Petasos can miss, and what a pin fixes and leaves open.
- Keep every profile's settings, secrets, plugin files and Python environment out of the agent's writable scope. A relaxed setting staged in another profile can take effect when that profile is used.
- Run the agent in its own account or container, holding only the files and credentials this work needs. Restrict network destinations separately from tool classification.
- Protect the dashboard's authenticated session from the agent's shell and HTTP tools. Loopback alone does not separate processes in the same account.

## Data and evidence

Petasos scans tool calls and tool results. It does not intercept model requests or every possible network path. For sensitive source data, review [egress limits](banking-egress.md) and choose where inference runs.

Set secrets through Hermes's plugin secret fields or its profile env-file mechanism; see [credentials](credentials.md). A signature can show that a record was not altered under the signing key. It does not encrypt the record, prove that no entry was deleted, or protect against a writer holding the key. Protect the event spool and its rotated sibling with permissions and retention controls.

Try it uses a private trial and does not run a tool or change a conversation's risk. Use it for representative inputs, then verify the intended host workflow separately. The [host evidence](../architecture/hermes-host-facts.md) states what was exercised and what remains unverified; no live gateway or kanban-worker proof is claimed.
