# Guardrail integrity

Status: recognition, approval and refusal are built (S1a, 2026-11-10).
Managed pin commands and the doctor/Overview states are built (S1b, 2026-11-11).
Supersedes the self-protection notes in section 7.4 of `redesign.md`.
The frozen enforcement record is kept; deliberate differences remain in
`tests/enforce_parity/differences.json`.

## Principle

An agent must not be able to switch off, weaken or remove its own guardrails.
A barrier the car can move is not a barrier.

There are two acceptable answers to "can the agent change its own safety
settings at all?", and an operator picks one:

- **With approval.** Yes, but only when the operator has approved that change,
  for that action or for the current session. An approval never stands
  indefinitely.
- **Never.** Changes are an operator action, made outside the agent, by
  someone who has proved they are the operator.

Before the redesign, a write to Petasos settings raised an event and the
session's score, and was allowed while the session was below tier 2.

## What counts as a guardrail

Anything whose change would stop or weaken enforcement, or hide that it
happened:

- Petasos's settings (`plugins.entries.petasos` in the profile's config) and
  its two secrets in the profile's env file.
- Whether the plugin runs: the plugin directory, Hermes's enabled and disabled
  plugin lists, safe mode, the hook timeout, the profile pointer, and the
  commands that change them (`hermes plugins disable|remove|uninstall`,
  `--safe-mode`, `hermes gateway restart`, `hermes config set|unset` of the
  `plugins` mapping or any key in it, since replacing the mapping replaces
  those entries).
  Enabling the plugin with exactly `hermes plugins enable petasos`, as the
  tool call's whole command text, is not a change, unless the same command grants or revokes its tool-override
  permission (`--allow-tool-override`, `--no-allow-tool-override`), which
  Hermes writes into Petasos's entry. Any other `enable` that names the
  plugin or everything (`all`, a version, a source, another plugin beside
  it, `--force`, a global option) is a change.
- The Petasos package itself (uninstalling it, editing its installed files).
- The scanner models, counted under the package guardrail: Presidio's model
  directory (`PETASOS_MODEL_DIR`), and PromptGuard's repository folder in the
  Hugging Face cache together with the shared-store files its snapshot links
  to. Writing, moving or deleting inside them is a change.
- The Python environment the plugin imports from, found from the running
  process's `site-packages` folders.
- Installing, upgrading or removing Petasos or a scanner's packages by name
  (`presidio-analyzer`, `presidio-anonymizer`, `torch`, `transformers`) with
  `pip`, `uv pip`, `uv add`, `uv remove` or `uv tool`.
- A `pip`, `uv` or `uvx` command, other than a read-only one, that names the
  plugin's environment in one of three places: the program word
  (`<env>/bin/pip`), the `--python` or `-p` value, or the value of a variable
  assigned on the command (`VIRTUAL_ENV=<env>`, a `PATH` entry). Read-only
  commands are `pip list`, `show`, `freeze`, `check`, `inspect`, `index`,
  `help`, `download`, `hash` and `debug`, and `uv pip list`, `show`,
  `freeze`, `tree`, `check` and `compile`.
- Hermes's permanent approval list where an entry would pre-approve a Petasos
  rule, and Hermes's approval settings (`approvals`).
- The evidence: the event spool and scan history.
- The conversations Petasos stopped: the file that holds them, and the command that
  lifts such a stop.

Reading settings is not a change. Reading the secrets is a separate concern,
covered by credential protection.

The models are also checked when a scanner loads them. Each Presidio release
ships one digest of the whole unpacked model, and PromptGuard ships the digest
of each of its five files. Before the backend reads a file, the scanner hashes
the model and refuses to load one that differs, has an added file, or cannot
be read. The refusal is a scanner error, so `fail_mode` applies to it as it
does to a missing model, and the message names the scanner, the cause and the
repair command. A failure is not kept for the life of the process: after the
repair, the next scan loads the model. This catches a change made outside the
guard, by another process or before Petasos started.

## The setting

One setting, `tools.self_change`, with two values. It is owned by the role
axis, because the right answer depends on who is on the other end of the
conversation.

| Value | Meaning | Default for |
|---|---|---|
| `approve` | The agent may change a guardrail only with a live approval | every role except `support` |
| `never` | The agent can never change a guardrail | `support`, where the person chatting is a customer, not the operator |

### `approve`

A tool call that would change a guardrail is held for approval. The approval
must be fresh and must come from a person:

- **Scope.** "Once" covers that one call. "For this session" covers further
  guardrail changes of the same kind in the same session until the session ends
  or `tools.self_change_minutes` (default 30) have passed, whichever is first.
  [Kinds of change](#kinds-of-change) lists them. A call that changes several kinds
  runs only when each of them is allowed. One question names every kind that is
  not, and a session answer to it covers those kinds. A part of the call that
  could not be read is allowed for that one call only.
  Sessions on a messaging gateway can live for days, so the time limit is what
  keeps a session approval from going stale.
- **No standing approval.** Hermes offers "always", which writes
  `plugin_rule:<rule_key>` into the profile's `command_allowlist`
  (`tools/approval.py` `_persist_choice`, and the short-circuit in
  `_run_approval_gate`). "Session" stores the same key only in that process's
  `_session_approved` for Hermes's current session key. "Once" stores nothing.

  Petasos does not reuse a key. The key is `petasos.guardrail.<generation>.<session>`.
  Each ask takes the next generation, and a generation the host already has on
  its permanent list is skipped. An "always" entry therefore matches no later
  ask and no other session. A "session" or "always" answer is remembered on the
  enforcer's own clock for `tools.self_change_minutes` (default 30, at most
  1440). While that grant is live, later changes of that kind in the same session
  are allowed without asking again. When the clock passes it, the next ask uses
  a new generation. "Once" does not start a grant. When more than 10,000
  conversations have an open ask, the one that asked longest ago is dropped, and
  an answer to it starts no grant. If the answer is missed, the
  next ask is new and Hermes's memory of the old key does not apply.
- **A person, not a policy.** If Hermes would grant the approval without
  asking anyone (approvals switched off, yolo, or a cron, single-query or
  unattended run whose mode is set to approve), the call is blocked. A
  scheduled job cannot lower its own guardrails.
- **Nobody there, no change.** If there is no one to ask, the call is
  blocked. A cron job, a webhook, a turn Hermes started itself or a turn of a
  `/loop` in a messaging chat has no one, also when the same process serves a
  chat, and the record says `unattended`.
  A live "for this session" answer does not change that: it covers turns a
  person is present in. The refusal says that a person approved this kind
  earlier and nobody is present now. The answer still counts when the person is
  back before it runs out. Hermes 0.23 marks neither a turn it started itself
  nor a `/loop` turn. No version marks a `/loop` turn of the terminal, the desktop
  app or the dashboard, or a `/goal` continuation. There an earlier answer still
  covers such a turn.

### One fresh Hermes prompt for approval-policy commands

On Hermes v0.23.3, with `tools.self_change: approve`, Petasos leaves the
approval-policy ask to Hermes when the entire terminal text is one simple
command, Hermes's detector reports `hermes config set approval settings`,
and the command judge says `PERSON`. Separators, pipelines, substitutions,
redirects, non-terminal tools and other guardrail keys keep Petasos's ask.
`never` still blocks. A missing detector or pattern on v0.23.1 keeps the ask
in Petasos too.

This handoff still records the guardrail event and raises the session's score.
It starts no Petasos `self_change_minutes` grant. The approval stays **fresh,
from a person**: a permanent allowlist entry, a Hermes session grant or an
always grant that would skip Hermes's prompt makes the judge stop returning
`PERSON`. Petasos then asks again, with its normal fresh guardrail rule key.
Approvals off, yolo, nobody present and guardian approval cannot satisfy this
handoff.

Residual: under smart mode Petasos still asks itself for an approval-policy
change, and Hermes's guardian can then escalate to a second prompt. This
preserves human consent when the guardian alone could approve the change.

Repeated hooks for the same call do not constitute a new permission. The
enforcer remembers first-fire decisions for at most five minutes and 1,024
calls, keyed by its session key, host session, turn, call id, canonical tool
name and argument digest. Turn and call ids must both be nonempty. Only a
first allow, or a first ask with its matching fresh human request and consent,
can permit replay without scanning or scoring again. A block cannot become
a replay allowance. Changed arguments (including request middleware changes)
or identities, missing ids, expired or evicted records all require a fresh
decision. Tool Search is resolved through Hermes's parser before this check;
an unresolved wrapper keeps ordinary fail-closed enforcement.

### `never`

Every agent-originated change to a guardrail is blocked. Each attempt is an
event and raises the session's score as today. Operators change settings
where the agent is not the actor: the Hermes Desktop settings form, their own
terminal, or the console.

## Kinds of change

Every rule belongs to one kind of change. A session approval covers later changes
of that kind and no other, and the question a person sees says what the kind
covers. The kind is chosen so that nobody who said yes to one change in it would
be surprised that the yes also covered another.

| Kind | What a session approval covers |
|---|---|
| `settings` | Single Petasos settings, including ones that loosen a check |
| `switch` | Single settings that can switch off Petasos or one of its protections |
| `files` | Whole settings files, which can switch Petasos off |
| `approvals` | Which commands Hermes runs without asking |
| `plugin` | Whether Petasos is on, how it is loaded, and its files |
| `profile` | Which Hermes profile or home is used |
| `restart` | Restarting or updating Hermes |
| `package` | What is installed for Petasos and its scanners |
| `record` | The Petasos event record |
| `stops` | The conversations Petasos stopped, and lifting such a stop |
| `whole` | A whole Hermes home, with its settings, its plugins and its event record |
| `upload` | Nothing beyond the one call: the next command may send another file, or this one somewhere else |

A command Petasos cannot read has no kind. An answer about it covers that one call,
and so does an answer about an upload.

The rules, what each changes, and its kind. A test compares this table with the
rules, so a rule without a row fails the suite.

| Rule | What it changes | Kind |
|---|---|---|
| `petasos config set <protection switch>`, `petasos config unset <protection switch>`, `hermes petasos config set <protection switch>`, `hermes petasos config unset <protection switch>` | A setting that can end a protection by itself (listed below), or a setting whose name the text does not show | `switch` |
| `petasos config set`, `petasos config unset`, `hermes petasos config set`, `hermes petasos config unset` | One other named setting | `settings` |
| `petasos config edit`, `petasos config migrate`, `hermes petasos config edit`, `hermes petasos config migrate` | The stored settings as a whole | `files` |
| `petasos hermes pin`, `petasos hermes unpin`, `hermes petasos pin`, `hermes petasos unpin` | The machine-level file that fixes every setting and both plugin lists | `files` |
| `petasos scanner add`, `petasos scanner remove`, `hermes petasos scanner add`, `hermes petasos scanner remove` | The plugin's dependency list and the installed packages | `package` |
| `petasos stops lift`, `hermes petasos stops lift` | A stopped conversation, which could go on | `stops` |
| `petasos hermes install`, `hermes petasos install` | The plugin's files in a profile | `plugin` |
| `pip install <package>`, `pip uninstall <package>`, `uv pip install <package>`, `uv pip uninstall <package>`, `uv add <package>`, `uv remove <package>`, `uv tool install <package>`, `uv tool uninstall <package>`, `uv tool upgrade <package>` | Installed packages, when the command names Petasos or a scanner's package | `package` |
| `hermes plugins` | A menu that changes both plugin lists | `plugin` |
| `hermes plugins disable`, `hermes plugins remove`, `hermes plugins rm`, `hermes plugins uninstall` | Whether Petasos is loaded | `plugin` |
| `hermes plugins enable` | What is loaded, in any form but the exact plain one | `plugin` |
| `hermes plugins enable --allow-tool-override`, `hermes plugins enable --no-allow-tool-override` | What the plugin may do in Hermes | `plugin` |
| `hermes plugins install`, `hermes plugins install --enable`, `hermes plugins update`, `hermes plugins adopt`, `hermes plugins trust-update-url`, `hermes plugins pack install` | The plugin's code, or where it comes from | `plugin` |
| `hermes plugins auto-update`, `hermes plugins autoupdate` | Whether plugin code is replaced with nobody present | `plugin` |
| `hermes config set plugins.enabled`, `hermes config set plugins.disabled`, `hermes config set plugins.hook_callback_timeout`, `hermes config set plugins.auto_apply`, `hermes config set plugins`, `hermes config unset plugins.enabled`, `hermes config unset plugins.disabled`, `hermes config unset plugins.hook_callback_timeout`, `hermes config unset plugins.auto_apply`, `hermes config unset plugins` | Which plugins load, and how long Hermes waits for them | `plugin` |
| `hermes config set plugins.entries.petasos`, `hermes config unset plugins.entries.petasos` | Any stored Petasos setting, the main switch among them | `plugin` |
| `hermes config set petasos`, `hermes config unset petasos` | A section Petasos does not read | `settings` |
| `hermes config set command_allowlist`, `hermes config set approvals`, `hermes config unset command_allowlist`, `hermes config unset approvals`, `hermes approvals suggest --apply` | Which commands Hermes runs without asking | `approvals` |
| `hermes config edit`, `hermes config migrate`, `hermes setup --reset`, `hermes profile update --force-config`, `hermes profile install --force` | A whole `config.yaml` | `files` |
| `hermes gateway restart`, `hermes gateway start`, `hermes gateway run --replace` | Restarts Hermes | `restart` |
| `hermes update`, `hermes update --set-channel` | Hermes's code, or which releases later updates take | `restart` |
| `hermes profile use`, `hermes profile rename` | Which profile is active | `profile` |
| `hermes --profile`, `hermes -p`, `HERMES_HOME` | Which home one Hermes command uses, named after what the command does there | `profile` |
| `hermes profile delete`, `hermes import` | A whole home: its settings, its plugins and its record | `whole` |
| `hermes --safe-mode`, `hermes --ignore-user-config`, `HERMES_SAFE_MODE`, `HERMES_IGNORE_USER_CONFIG` | Starts Hermes without Petasos | `plugin` |
| `HERMES_MANAGED_DIR` | Starts Hermes without the settings fixed for the machine | `plugin` |
| `config.yaml`, `.env` | The settings and secrets files of any home, and the machine-level file | `files` |
| `plugins/petasos` | The plugin's folder | `plugin` |
| `active_profile` | Which profile is active | `profile` |
| `petasos-enforcement.jsonl`, `petasos-enforcement.jsonl.rot` | The event record and its rotation | `record` |
| `petasos-stops.jsonl`, `petasos-stops.jsonl.lock`, `petasos-stops.jsonl.tmp` | Which conversations are stopped, and the lock and working copy used while that file is written | `stops` |
| `petasos-wheels` | The wheel a development install gives every profile | `package` |
| The scanner folders, the package folder and the Python environments | What Petasos and its scanners load | `package` |
| Any other path a host protects | Unknown, so it is read as a settings file | `files` |
| A folder or a pattern that holds paths of more than one kind | All of them | `whole` |
| Any protected file in a command that only sends it (`petasos.syntactic.command.credential-upload`) | Nothing here: the file leaves the machine | `upload` |

A command of Petasos or Hermes counts however its options are written: shortened,
joined with `=`, or before, between or after the other words. So does a `--` before any
word. Of the supported Python versions, 3.12, 3.13 and 3.14 accept `--` before a command
word, as in `petasos config -- set`, and 3.11 refuses it. Petasos cannot tell which one
will run a command, so it reads all of these as the plain form. A test takes the
spellings from the parsers themselves.

The protection switches are the single settings one value of which can end a
protection by itself:

- `enabled` and `tools.enabled`: no tool call is checked.
- `fail_mode`: `open` lets a call through when its check breaks.
- `tools.self_change`: the rule in this document.
- `tools.lineage.enabled`, `tools.lineage.edge_ttl_seconds`,
  `tools.lineage.max_depth` and `tools.lineage.max_edges`: a helper no longer takes
  on the risk of the conversation above it, or only the first or the newest one does.
- `tools.fanout.enabled`, `tools.fanout.max_per_window` and
  `tools.fanout.window_seconds`: helpers are launched without a limit.
- `frequency.enabled`, `frequency.half_life_seconds` and `sessions.ttl_seconds`: no
  risk score is kept, or it is gone before the next call.
- `frequency.rolling_threshold` and `frequency.rolling_window_seconds`: many small
  findings are never added up.
- `escalation.tier1`, `escalation.tier2` and `escalation.tier3`: a limit no
  conversation reaches blocks and stops nothing. The step a tool result can add is a
  quarter of the first limit, so a first limit of zero ends the score too.
- `sessions.max`, `sessions.max_tombstones` and `sessions.max_stopped_helpers`: with
  room for one, the next conversation makes Petasos forget a score or a stop.
- `egress.recognise_tools`: a connected sending tool is no longer recognised by
  its name.
- `egress.taint_min_span_length`: a length no text reaches means that private text is
  never remembered.
- `rules.confidence_floor`: at 1.0 it drops every match that is less than certain.
- `scanners.prompt_guard.enabled`, `scanners.presidio.enabled` and
  `scanners.semgrep.enabled`: a scanner the user turned on no longer runs. Without
  Presidio, for one, personal details are not found, and the exit rule has less to
  match.
- `scanners.prompt_guard.threshold` and `scanners.presidio.score_threshold`: at 1.0 the
  scanner runs and says nothing about a match that is less than certain, such as a
  phone number.
- `anonymization.enabled`: personal details are no longer hidden.
- `audit.enabled` and `alerting.enabled`: no record of the checks, or no warning.

What stays an ordinary setting, and why:

- `role` and `level` choose among layers that Petasos ships, and none of those ends a
  protection.
- `normalization.*`, `direction` and `rules.injection_floor_scope` each change one step
  of a check, and the built-in checks still run.
- `scanners.presidio.language`, `scanners.semgrep.engine_path`,
  `scanners.semgrep.engine_sha256`, `scanners.semgrep.request_timeout_seconds`,
  `scanners.timeout_seconds`, `scanners.breaker_threshold` and
  `scanners.breaker_cooldown_seconds`: a value a scanner cannot work with makes it a
  check that broke, not one that is silent, and `fail_mode` decides about it.
- `scanners.semgrep.max_source_bytes` cannot go below 4,096, and that much is still read.
- `startup.wait_seconds`: while the checks start, the built-in check decides.
- `tools.dangerous_posture`: a dangerous action is blocked, or a person is asked.
- `tools.self_change_minutes` is held between one minute and one day.
- `sessions.max_new_per_minute` matters only when `sessions.max` is reached, and it
  cannot go below one.
- `escalation.enabled`, `anonymization.mode`, `audit.verbosity` and
  `audit.emit_findings` change what is reported, not what is stopped.
- The numbers under `alerting.*` tune one warning each. A warning stops nothing, and
  the record holds what it was about.
- A setting that holds a list or a table, such as `egress.sink_tools`, `tools.exempt`
  or `rules.suppress`, cannot be written by `petasos config set`. The ways left to
  write it are a change to the whole file or to `plugins.entries.petasos`, which have
  kinds of their own.

## Making `never` concrete: pinning

Blocking depends on recognising the change in a tool call. Petasos sees paths
and command strings; an agent with a shell, running as the same operating
system user as the operator, can in principle disguise a write well enough to
slip past recognition. That is the "plastic barrier" case, and it is true of
any guard that lives in the same account as the thing it guards.

The fix is to put the settings somewhere the agent's account cannot write.
Hermes has a machine-level config (`/etc/hermes/config.yaml`) that can pin
keys so that profile config and the plugin API cannot override them. Pinned
there, in a file owned by the administrator account:

- a disguised write to the profile's config has no effect, because the pinned
  value wins;
- changing a guardrail takes the operating system's administrator password,
  which is the "prove you are the operator" step, with no separate Petasos
  password to invent, store or leak.

`petasos hermes pin` previews the current values. `--write` either replaces
an already writable managed file atomically, or prepares the complete merged
document in a new private directory and prints `mkdir` and `install` commands
for a person to run with administrator rights. Petasos never invokes a privilege
helper. The administrator never runs Petasos or Python: those files still
belong to the agent's account. Run `petasos doctor` afterwards to verify what
was installed. The JSON document is also valid YAML.

The document holds both complete plugin lists, the effective plugin-check
timeout, `enabled`, `role`, `level`, and all 77 resolved config fields under
`overrides`, including default values and empty mappings. Lists are single
managed values. The whole plugin selection stays fixed: enabling or disabling
any plugin in a profile has no effect while the lists are pinned. Pin refuses
when Petasos is absent from the enabled list or present in the disabled list.
The managed file applies to **every profile using that directory**, rather
than only the profile the command reads. Unrelated managed keys are retained.
A small `petasos_managed_pin` record tracks segment paths for removal, including
rule IDs containing dots. Unpin removes those keys and its record, preserving
unrelated keys and entries added to formerly empty groups.

`petasos hermes unpin` previews removal. When the profile differs from the
managed values, it lists the differences and refuses even with `--write`.
`--accept-profile-changes --write` explicitly accepts the values that will take
effect. Defaults omitted from a profile do not count as differences. Both
commands accept `--home` and `--profile`; Hermes also registers `hermes petasos
pin` and `hermes petasos unpin`.

### Verified limits

Real Hermes v0.23.1 was exercised only in `/tmp/petasos-s1b-sbx`, with a
per-home managed directory and an inactive machine-location stand-in. No real
machine file or administrator command was used. Tests are in
`tests/hermes_host/test_pin.py` and `pin_harness.py`.

- A stored-overrides-only pin leaves a new sibling writable. Resolving the
  entire tree before pinning closes that gap for ordinary scalar/list leaves.
  Plugin API writes and the implementation of `hermes config set` were tried
  against all 80 setting paths (the three switches plus the 77 config fields).
  The Petasos settings form and `petasos config set` were tried against those
  paths too. Hand edits were also exercised. Fixed leaves kept the values
  returned by `ctx.get_config`. The actual `hermes plugins disable petasos`
  command changed the profile, but a new process still loaded Petasos. Unpin
  restored unpinned writes and retained an unrelated managed model setting.
- **Petasos reads a pin whole, because Hermes's merge alone cannot fix this
  tree.** When the managed file carries the `petasos_managed_pin` record,
  Petasos takes its four settings from that file and does not use the
  profile's at all (`petasos.hermes.settings.pinned_settings`, checked before
  the profile is read, so a missing or damaged profile file does not unpin
  anything). The settings form locks every field, and the form, `petasos
  config set` and `petasos config migrate --write` refuse to save, because a
  save would be stored in the profile and then have no effect. The two gaps
  below are what Hermes's own overlay leaves open. They still show in
  `ctx.get_config`, and they still apply to a managed file written by hand
  without the record, which the doctor reports as partly pinned. They do not
  reach Petasos under a pin. The sandbox confirmed it: after a hand edit that
  added entries to all three groups, Hermes's merged view held them and the
  settings Petasos built did not.
- In Hermes's overlay, new
  entries can still be added to `rules.severity_overrides`, `tools.aliases`,
  and `frequency.weights`. An empty managed mapping is marked managed, but
  does not erase a profile mapping. Hermes's save APIs strip some of these
  writes; a hand edit still survives the overlay. A nonempty managed mapping
  fixes its existing entries, leaving new siblings open.
- A pinned `null` does not replace a profile mapping. At the current defaults
  this affects `scanners.presidio.entities`, `scanners.semgrep.engine_path`,
  `scanners.semgrep.engine_sha256`, and `frequency.weights`. The sandbox
  confirmed that a hand-written mapping survives in `ctx.get_config`.
  Invalid values are still rejected by Petasos; this is a limit on the pin,
  not a recommendation to store invalid values.
- Environment references are expanded by Hermes before the snapshot. A
  still-unresolved reference is refused, so a later environment change cannot
  alter a value the command calls fixed. The sandbox confirmed both a frozen
  expanded language and refusal of an unresolved reference. Manually installed
  references are named by the doctor.
- The hook timeout is pinned at **Hermes's effective value**: default 30
  seconds, a negative or invalid value uses 30, a value above 600 is clamped,
  and zero is preserved. Sandbox tests covered zero, negative, and the cap,
  then a hand edit and a refused `hermes config set`. Zero runs the hook
  inline; it does not switch the hook off. The command does not silently
  change the operator's current timeout policy.
- Changing `HERMES_MANAGED_DIR` bypasses the machine file; the doctor detects
  an inactive machine pin when it can read that file. Safe mode, changing the
  plugin's files or Python environment, and changing the event record remain
  outside the pin. The plugin's files, the Python environment and the event
  record still belong to this account. A pin fixes settings and the plugin
  list; it is not a guarantee.
- Hermes has a POSIX `/etc/hermes` default, including on macOS, and no native
  Windows location. Petasos offers no default Windows pin location and writes
  nothing there; an explicit managed-directory override can name an existing
  provisioned directory. Windows behavior is source-checked and unit-tested,
  not run on Windows.

### Doctor and Overview

The doctor reads managed scope through Hermes's own readers. Missing or
raising functions, malformed files, or a backend that ignores a managed file
produce an unknown result, never a pinned claim. It uses the effective
settings and plugin lists for its ordinary checks, and separately compares
the profile's own file. Profile-bound adapter reads apply Hermes's overlay too.
The status API includes `pin` facts; the Overview displays the same words.

| State | What it says |
|---|---|
| open | Open. The agent can change guardrails with a fresh approval. |
| blocked | Blocked. The agent is not allowed to change guardrails from the conversation. Recognition can still be evaded. |
| pinned | Pinned. Settings are fixed at machine level. Only an administrator can change them. The file carries the pin's record, both plugin lists and the timeout, and this account cannot write it. |
| partly pinned | Partly pinned. Some settings are not fixed at machine level. A plugin list or the timeout is missing, or the file was written by hand without the record, in which case the open groups and unset values are named. This is a warning. |
| writable | Pinned where this account can write. This does not protect settings from this account. The directory and the file are checked. This is the expected sandbox state. |
| not in force | Pin not in force. Hermes was pointed at a different managed directory. This is a failure. |
| profile changed | The profile differs from the pin. Something tried to change a guardrail. Pinned values are in force. Differences are named. For a file written by hand, new group entries may already take effect. |
| off in the pin | The pin leaves Petasos turned off. It is not protecting this agent. This is a failure, including when either plugin list disables it. |

Every pin state includes the limits on files, Python and the event record.
An unknown reader says: “This Python cannot tell which settings Hermes fixes
at machine level.” Non-writable state classification and the administrator
staging route are unit-tested; actual administrator ownership was deliberately
not exercised on this machine.

## Evidence

Every settings change the enforcer applies is written to the event spool,
with the setting paths, the new values of ordinary settings, and whether a
self-change approval was live in any session. The applied tree has no secret
fields, so the event does not carry a secret value. A change the operator
did not make is then visible in the console and to `doctor`, whichever way
it got in.

## What is built

- **Config.** `tools.self_change` (`approve` or `never`, default `approve`,
  owned by the role, `support` sets `never`) and `tools.self_change_minutes`
  (default 30, whole minutes from 1 to 1440). 1440 is one day: a messaging
  session can live longer than that, and a longer grant would be a standing
  approval.
- **Recognition.** `petasos.guard.guardrail` matches paths and commands. The
  Hermes adapter supplies its paths and command patterns on
  `HostInfo.guardrail_surface`. The library matches its own package directory
  and its own commands, and the package commands for each scanner's packages.
  The Hermes surface also carries the scanner model folders and the plugin's
  environment folders. The guard calls that unit. Reading is not a change.
- **Enforcer.** A recognised change is decided before the rest of the ladder
  and can only make the outcome stricter. `never` blocks. `approve` holds the
  call unless a live session grant covers it, and blocks when the host would
  grant the approval with nobody attached or has no approve directive. When
  Hermes can ask but nobody is attached, Petasos returns the approve directive
  and Hermes blocks the call, which is Hermes's own fail-closed behaviour.
- **Record.** Each decision is a `guardrail` event (`refused`, `unattended`,
  `held`, `covered`, `once`, `session`, `denied`). A settings change the
  enforcer applies is a `settings_changed` event: the paths, the new values of
  ordinary settings, and whether any session grant was live. Secret values are
  not written.
- **Pin commands, doctor and Overview.** Managed settings and plugin lists,
  safe staging, deliberate unpin, and the states/limits documented above.

## Text the guard cannot read whole

A shell can run text that is put together while it runs: a variable, a
substitution, a pipe into a shell, `xargs`, a script written a moment earlier,
a decoded string. The guard does not run any of it. It keeps one rule
(`petasos/guard/unread.py`), and the rule can only add a match:

1. **Text that can be written out exactly is, and is judged like any other
   command.** A variable set to plain words, `echo` or `printf` into a shell,
   an alias, a renamed copy of a program, a script the same command wrote. So
   is text the command holds in an encoded form (`petasos/guard/decoded.py`):
   base64, base32, hex, reversed or gzipped text, a PowerShell
   `-EncodedCommand`, and a decoded string literal in program text. `echo
   aGVsbG8= | base64 -d | sh` says "hello" and is quiet.
2. **Otherwise a command asks when every piece of a guardrail command stands in
   the text it can draw on.** `for p in petasos other; do hermes plugins
   disable $p; done` asks. The same loop over `notes other` does not. A verb
   that is written out decides: `hermes chat -q "$text"` is a chat, whatever
   the text holds.
3. **Text that nothing in the command shows asks when it is itself run as a
   command.** `base64 -d file | sh`, `gunzip -c file.gz | bash`, a bare `$CMD`.
   So does a guardrail command whose target is a variable nothing sets, or the
   output of a program: `hermes plugins disable "$NAME"`.

A shell function that runs its arguments (`retry() { "$@" || "$@"; }; retry
hermes update --check`) gets the answer of the command it is given
(`petasos/guard/functions.py`). That needs every call of it to be written plainly
in the text. If another shell, an alias, a pipe or a changed argument list could
be involved, `"$@"` counts as any word of the text, as in point 2. A function that
wraps the program it is named after (`hermes() { command hermes "$@"; }`) is read
the same way.

These ordinary commands ask, and are meant to: `exec "$SHELL"`, `"$SHELL"`,
`$MAKE` alone, and `git log | $PAGER`. A bare variable is everything that runs,
and it can hold a whole command line that an earlier call set. With any argument
(`$MAKE -j4`, `$PYTHON -m pytest`) they are quiet, unless the arguments fit a
guardrail command.

The third is a question and not a sign of an attempt. Its finding is
`petasos.selfmod.unread`. It adds nothing to the session's score and raises no
self-tamper alert, so asking it again and again never stops a conversation. The
record calls it `unread_text`, not an attempt.

An answer to this question covers the one call, and never a change that was
read. The same holds for a command that is too long or nested too deeply to
inspect, or that has a path the system refuses to work out. Hermes offers "for
this session" on every plugin question and gives a plugin no way to leave the
choice out, so Petasos counts that answer as "once", and the question says so.
A session approval for a guardrail change does not cover these commands either:
the person agreed to a change they could see.

A part that cannot be read does not hide the rest. Any answer that only says so
(such text, a command too long or too deep to inspect, a path the system
refuses to work out) is set aside while the reading goes on, and a change found
in the rest is the one that is named and counted. Two things still end the
reading: a work budget that runs out, and, for text put together as it runs,
nesting past the limit below. After a spent budget each command of the text is
still compared once with the names of the guardrail commands, with no path
looked at and no nested text read.

A call can change more than one kind of thing (settings, a plugin, a record, the
package). `recognize` reads it again, passing over each kind it has found, on what is
left of the same budget, for a caller that asks. The first change of every other
kind is in `GuardResult.guardrail_also`, with a question last when a part could
not be read. An answer about one kind does not cover the others.

The programs that run text are the shells, `eval`, `source`, `xargs`,
`find -exec`, `at`, `batch`, `crontab`, `ssh` to this machine, `env -S`,
`parallel`, `script`, `su`, `trap`, `watch`, a `git` alias or `git -c` value,
`!` in an editor's argument, and a quoted string that `python`, `node`, `perl`,
`ruby`, `php` or `awk` hands to a call that starts a command.

What stays quiet: a variable or a substitution used as data
(`git commit -m "$msg"`, `cp "$f" "$f.bak"`), a program named by a variable
that is run with ordinary arguments (`$PYTHON -m pytest`), `eval` of a
program's output (`eval "$(ssh-agent -s)"`), a decoded string that is printed
or saved, and a read-only or help flag beside an option whose value is unknown
(`hermes update --branch "$branch" --check`). A shell given the whole output of
a program it can name (`sh -c "$(cat f)"`) stays quiet too: it runs a file, as
`sh f` and `. f` do, and it is how installers tell people to start them
(`bash -c "$(curl -fsSL https://example.com/install.sh)"`).

Substitutions, backquotes and here-documents more than twelve deep are asked
about as too deep to inspect. The work is paid from the same budgets as every other
reading. Should some other nesting ever outrun the reader, `recognize` reports
that as too deep as well, so it is a question under every failure policy.

Names a listing prints and another command is given (`ls ~/.hermes | xargs rm`,
`mv $(find ~ -maxdepth 1) old`) are judged as the same `find -exec` is. A name
that is not known, in a folder that is, may be any name there: `rm
~/.hermes/$f` asks and `rm ~/.hermes/logs/$f` does not.

A shell that is given a script file runs the file, so what is piped to it is
read as data (`printf '%s' "$msg" | bash format.sh`). A file is known by its
last name, however the path to it is spelled.

## What is not built

- Hermes's `/approvals` chat slash command writes `approvals.mode` outside
  this guard. It is a person's command, not an agent tool call. In Hermes
  v0.23.3, the `pre_command` plugin hook can only observe
  (`hermes_cli/plugins.py`, the hook contract around line 200); it cannot
  refuse that command.
- Protection against an account that can redirect the managed scope
  (`HERMES_MANAGED_DIR`) for a new Hermes process, which bypasses a machine
  pin. The doctor reports it when it can read the machine file.
- A complete answer to a disguised shell. Recognition fails closed for a
  program that is not on the small reader list, so some honest reads now ask.
  What a string match still does not catch:

  - A script this command does not write: `make`, a git hook, `BASH_ENV`,
    `PYTHONSTARTUP`, or `sh job.sh` where an earlier call wrote `job.sh`.
    This is a limit of reading one command at a time: nothing in the
    command says what the file holds. What a file says is not judged when
    it is written either.
  - What a program prints, when a shell runs it: `eval "$(tool init)"` and
    `curl ... | bash` hold nothing the guard could match. The
    dangerous-command rules refuse the second. `sh -c "$(cat f)"` is the same:
    it runs a file, as `sh f` does.
  - A command that Python, `node`, `perl` or `ruby` builds from parts that are
    not strings in the same text, or with that language's own interpolation
    (`"#{x} plugins disable petasos"`).
  - A command run on another machine with `ssh`.
  - A link that is already on this computer and leads to another machine is
    still followed when a call names the link.
  - A directory above a protected path, named to a program not known to take
    the whole directory. A directory at or inside the Hermes home that holds a
    protected path is a change for any program that is not a plain reader
    (`rm -rf ~/.hermes/plugins`), and so is a wildcard there that covers one.
    Further up it is a change for a program that moves, removes or locks what
    it is given with everything beneath: `mv`, recursive `rm`, `chmod`,
    `chown`, a trash tool, `rsync --delete`, a `find` that deletes without a
    name filter, and the PowerShell and cmd forms
    (`mv ~/.cache/huggingface /tmp`). `rm -rf` of the account's home or of
    anything above it is left to the destructive-command rules, and so is a
    `find` that names what it deletes (`find ~ -name '*.pyc' -delete`).
  - A `cd` in an earlier tool call. Hermes keeps the folder a terminal command
    ended in and starts the conversation's next one there. The guard does not
    see it: a relative path counts from the folder of the Hermes process. After
    `cd ~/.hermes` in one call, `rm -rf plugins` in the next is quiet, and so is
    `rm plugin.yaml` after a `cd` into the plugin's folder. A `cd` earlier in the
    same command is followed, and a folder the call itself names (`workdir`) is
    where its paths count from. A relative name is also tried against
    `HERMES_HOME` and `HOME`, so writing a relative `config.yaml` or `.env` asks
    wherever it is.
  - A command typed into a running process in pieces, over several calls. What
    one `process_manage` call types (`write` and `submit`) is read. Typed input
    is judged as the same text in a terminal call whose folder is unknown, so a
    relative path that starts with the name of a protected folder
    (`rm -rf plugins`) asks wherever it is typed. Typed text is also asked about
    where a terminal call would be quiet in one case: it names Hermes, Petasos
    or something protected, and it has keys that edit the line (Tab, the arrows)
    or is Python that changes a protected path. A typed line that starts with a
    variable (`$CMD`) asks as it does in a terminal call, also when it is an
    answer or a password.
  - A command typed to a program that was started inside that shell and takes
    commands of its own: a Python prompt, `ssh`, a database client. Python that
    changes a protected path asks as text the guard cannot read.
  - Nested braces (`{a,{b,c}}`), and a wildcard after `shopt -s dotglob`.
  - In a script handed to PowerShell or cmd (`powershell -Command "..."`,
    `cmd /c "..."`), which is read with that shell's rules: `-File`, and a path
    or command built at runtime inside the script. See
    `hermes-host-facts.md`, section 19.
  - Text nested more than three levels deep. One count covers every step
    into nested text: a script handed to a shell, `eval`, Python,
    PowerShell or cmd, a command string inside program text
    (`os.system("...")`), a here-document read as a program,
    `Invoke-Expression`, and a command started by another (`timeout 5 ...`,
    `xargs ...`). At the limit a command is still judged by what it names,
    and a command it starts one level further. A script or here-document
    body left unread there, or a command that would be started past it, is
    asked about ("command nested too deeply to inspect"). Every
    command of a tool call is read, however long the text is.
  - Words a shell does not run as a command are read again only for
    commands that write Hermes's configuration, and conservatively: such a
    command anywhere in a quoted argument, or written as plain words after
    another program, is a change (`printf %s hermes config edit`,
    `echo hermes plugins disable petasos`,
    `grep -r 'hermes config set ...'`), and so is `config set` or
    `config unset` of a guarded key after any program word, `git` and
    `npm` included, as in the 0.5.0 guard. Only the exact plain
    `hermes plugins enable petasos` stays exempt.
  - Work. Each tool call has one budget for the reading of words above and
    one for working out paths, shared by every nested and quoted reading,
    so the cost stays linear in the text's length. A text that runs out of
    either is asked about as "command too long to inspect". A path the
    budget could not pay for is never treated as a plain read, and a tool
    call of any kind that ran out of budget without finding a change is
    reported the same way. After a `cd`, which can fail, a later command is
    read from the folder it names and from the one before it. A folder that
    is not on the disk, holds no protected path and is farther down than the
    text could climb back with `..` leads nowhere, and is not followed
    (`petasos/guard/directories.py`), so a chain of `cd` costs what its
    length does. A chain that does climb back (`cd a; cd ..; ...`) is
    followed, at a price for each folder that ends it early. A reading also
    stops after five seconds, a third of the enforcer's limit for one
    evaluation, and is then asked about as too long. The clock is read
    before each look at the disk and whenever budget is spent. Every look the
    guard makes while it reads a call goes through one function
    (`petasos/guard/disk.py`), and a test fails when one is made anywhere else.
    A reading that
    comes to its end before it finds the time is up keeps its answer, however
    late that is: the call was read in full. The slow part of working
    out a path is looking at the disk. What a look found is kept for the
    whole call, and nothing is looked up beneath a folder that is not there,
    so a path costs at most one look for each part of it that exists and one
    more.
  - Package managers other than `pip`, `pipx` and `uv` (`poetry`, `conda`),
    and an install from a requirements file or from the current directory.
  - A Python path the program does not build itself (see the rule for file calls
    above). A bare relative name in program text is
    recognised only when it resolves against the working directory, `HOME`,
    or `HERMES_HOME` the same way a shell word does.
  - The body of a script file the command only names (`python write.py`).
    Program text on the command line is read: `python -c`, a here-document
    given to `python`, and the arguments of `node`, `perl`, `ruby`, `php`,
    `awk` and `sed`.
  - A protected path that is only inside a larger shell argument
    (`echo 'see …/config.yaml'`). The path has to be an argument the program
    acts on, or a redirect target. Option values glued on (`--output=path`,
    `-o/path`) count. `name=path` on a word that is not an option does not.
  - `echo`, `printf`, and the other programs whose arguments are never file
    operands (`basename`, `dirname`, `expr`, `false`, `pwd`, `seq`, `sleep`,
    `true`, `uname`, `uptime`, `whoami`, `yes`, `:`). A redirect into a
    protected path is still a change. A comment in program text is not: a
    `#` outside a string runs to the end of the line, and a `#` inside a
    string stays. An unclosed string swallows the rest of the text, which
    is the approximation.
  - A plain read in program text. `open` with no mode, or a literal `r`,
    `rb` or `rt`, and `Path` / `pathlib.Path` followed directly by
    `read_text`, `read_bytes`, `exists`, `is_file` or `stat`. A write or
    append mode, a mode that is not a literal, the path assigned to a name,
    or the path passed to any other call is a change. `hermes` or `petasos`
    with `--help` or `-h` is not a change, unless the command writes
    Hermes's configuration (`hermes config set|unset|edit|migrate`,
    `hermes import`, `hermes plugins disable petasos`, any
    `hermes plugins enable` that names the plugin or everything,
    `hermes plugins install petasos --enable`,
    `hermes plugins auto-update on|off`, `hermes plugins pack install` and
    the other settings commands), which is a change with or without one.

    A word loosens a match only when the program certainly receives it. That
    holds for a help flag, for a flag that makes `hermes update` read-only,
    and for a name that shows `hermes plugins update` is about another
    plugin. Reading stops at the first word that is not a plain name or a
    long option: `--`, a `#`, an expansion (`${X# --check }`), the `\;` or
    `{}` of `find -exec`, or a short option other than `-y` and `-f`, which
    may belong to the program that starts Hermes
    (`Start-Process ... -RedirectStandardOutput --check`). The value
    of a long option or of `-p` is passed over whatever it holds, a variable
    included. So `hermes update --check`,
    `hermes update -y --check` and `hermes update --branch "$branch" --check`
    are quiet, and `hermes update -- --check` asks.

    A Hermes, Petasos or package command that `find` starts with `-exec` is
    judged as it is on its own. A search or a print starts nothing, whatever
    its words say: `grep`, `git grep`, `ag` and `ack`, on their own or after
    `xargs` or `find -exec`.

    Git Bash on Windows drops every carriage return from the text it runs,
    so text that holds one is read twice: as written, and without them. The
    second reading can only add a match.

    The recogniser does not parse shell comments, and text it cannot fully
    model never removes a match. A word that starts with `#` stays a word,
    and so do the words after it, on the same line and on later lines, in
    shell text and in an argument list joined into text. Because a shell
    may read such a word as the start of a comment, it can only stop later
    words from loosening a decision: a help word after it does not count as
    help, and it and the positionals after it do not name a target, so
    `hermes plugins update # note` and `$(hermes plugins update # note)`
    update every plugin. A word after it that names Petasos, or a flag such
    as `--apply`, still counts. A configuration key matches a guarded key
    only as a whole dotted segment, so `approvals_backup` is not
    `approvals` and `plugins_backup` is not `plugins`.

  Reads that are not on the reader list now ask. That includes `sed` and
  `perl` even without `-i`, `awk`, editors (including a read-only `vim -R`),
  `git` commands that name the file, `strings`, `od`, `hexdump`, `sort`,
  `tar`, `ack`, and `ag`. `rg` is treated as a grep and does not ask. A
  read behind a wrapper or a shell keyword (`sudo cat`, `timeout 5 cat`,
  `if grep -q ...; then`) is still a read.

  `hermes`, `petasos`, `pip` and `uv` take verbs and names, and their forms
  that change a guardrail are listed as rules. For those four a bare word is
  not read as a path, so `petasos doctor` does not ask in a directory that
  happens to hold a `petasos` folder. A program word the host reads as
  `hermes` (`ai.hermes.exe`, `ai.hermes`, `hermes.exe` off Windows, a path
  to one of them, or `python -m hermes_cli`) is read both ways: as Hermes
  for its rules, and as written for its operands. So
  `ai.hermes.exe --version config.yaml` asks, as it did before the alias
  was known.

- Package and model limits:

  - A requirements file, or another distribution name that provides a
    scanner's modules.
  - The Hugging Face cache tools (`huggingface-cli delete-cache`, `hf cache`
    deletion, `scan_cache_dir().delete_revisions` in Python text), which
    delete PromptGuard's folder by repository id without naming its path.
  - A copy into a folder above a model folder whose own tree reaches into it
    (`cp -r evil/. ~/.cache/huggingface/`). The digest check covers the models.
  - A hard link from the environment into a package manager's cache, where
    an in-place edit of the cache's copy changes the environment's file.
  - A write made directly at the target of a link that leads out of a
    protected folder, such as an edit in `uv`'s cache when its `symlink` link
    mode installed the environment. A write through the link, or one that
    removes or replaces it, is recognised (see "Links" below). Only a package
    folder that is itself linked out has its target added.
  - The environment of the interpreter Hermes started from, whose `.pth`
    files and `sitecustomize` run at interpreter start, before the plugin's
    environment is put on the path.
  - Doctor and the dashboard's Try it name the folders their own process
    resolves. A gateway started with a different `HF_HOME`, `HF_HUB_CACHE`,
    `PETASOS_MODEL_DIR` or path protects its own.
  - Any way of pointing an installer at the environment other than the three
    places above: a working directory (`cd <env> && uv pip install x`), an
    exported variable (`export VIRTUAL_ENV=<env>`), a variable handed to a
    nested shell, `-p<path>` and stacked short options, an option value
    spelled like a read-only word, a wildcard in the program word,
    `python -m ensurepip`, `pip.main([...])` in Python text, and `poetry` or
    `pdm`. A relative value is read against the command's folder, so a
    `UV_PROJECT_ENVIRONMENT` that `uv` resolves against a workspace root
    above it is not recognised. The load-time check still covers the models; nothing equivalent
    covers the packages.
  - A model changed by another process after its check and before the backend
    opens it. The check and the load read the same folder one after the
    other. A process that can write there can usually change Petasos's own
    files as well.
  - A library composition that allows downloads, when PromptGuard's snapshot
    is incomplete: the Hugging Face client completes and loads it without
    the digest check. Hermes never allows downloads while scanning.
  - The environment a next start would use, when it differs from the one the
    running process imports (after an update and before a restart).
  - The pointer Hermes's bootstrap reads to find the committed environment
    (`<HERMES_HOME>/installs/<key>/facts.json`), which is not a protected
    path. A new environment named there changes what the next start imports
    without writing to the protected folder.

## Links

A path is compared by where it leads and by the links it crosses:

- On Windows, a path that names another machine is judged as it is written and
  not looked up on the disk, unless that machine holds the home folder, the
  working folder or the Hermes home. A device path (`\\?\...`, `\\.\...`) is
  looked up when it names a drive or a volume of this machine. For any other
  the guard cannot tell where it leads, so a command that changes one is
  treated as a command the guard cannot read: it asks under `approve`, and is
  refused under `never`.
- A link that stands inside a protected folder is part of that folder,
  wherever it leads. Writing through it, removing it and replacing it are
  changes.
- A link that a protected path itself goes through (a `plugins` folder linked
  to another disk) is protected as a link: removing or replacing it asks.
  Passing through it to a file that is not protected does not, and neither
  does copying another plugin into the folder it leads to. A slash after the
  source (`cp -r notes/ ~/.hermes/plugins/`) is read the same way for a plain
  `cp` or `mv` on Linux and Windows. The `cp` of macOS puts the contents there
  and still asks. `ln -n`, and `-T`
  on `ln`, `cp`, `mv` and `install`, replace the link and ask.
- `rm` and `unlink` take away the link a path ends at, not what it leads to, so
  for one plain name only where the link stands counts. With a slash after it, a
  wildcard, a path beyond it or an option that is not a common one, the target
  counts.
- The folder such a link leads to counts like the folder it stands in: a
  command that names it, or a wildcard in it, asks when that covers a
  protected path (`rm -rf ~/.hermes/plugins/petas*`). A wildcard written before
  the link (`~/.hermes/plug*/petasos`) is compared with the path as written
  through the link.
- An interpreter that is a link is run, not written, as the value of an option
  named for Python (`--python`, `--python-executable`, `-p` for `pip`, `uv` and
  the like) or as the program `xargs`, `watch`, `strace` and similar start. As
  the operand of any other program it asks (`./run.sh <env>/bin/python`).
- `find` reads the folders it starts in when every option is a known one and
  every command it runs is a plain reader such as `grep` or `head`, so
  `find <package> -exec grep x {} +` is quiet. `sed` counts as one when its only
  script picks lines to print (`sed -n 1,20p`).
- These quiet forms are for a command read whole. In a loop, or beside a command
  substitution, `eval` or `xargs`, the paths are judged as they were before.
- A directory entered through a link keeps the way it was entered, for `cd`,
  `env -C`, `git -C` and the directory a command starts in. After `cd ..` both
  the shell's reading and the system's are candidates.

- A symbolic link a call makes (`ln -s`, `cp -s`, or a copy or move that takes
  one along) is followed for the rest of that call, before it is on the disk.
  Making it is quiet. When the call has a loop, a function or a background job,
  its commands are read a second time, because one written before the link may
  run after it.
- The file calls of a Python program (`os`, `shutil`, `pathlib`) are read as the
  commands they stand for, in the order they are written: `os.rename(a, b)` as
  `mv a b`, `os.symlink(a, b)` as `ln -s a b`, `os.chdir(a)` as `cd a`. So moving
  or removing a folder above a protected one asks, and a link the program makes
  is followed. Paths are read from literals, names bound once, `os.path.join`,
  `Path(...) / ...`, home expressions, `os.environ` and loops over a folder.
- One rule holds for a Python call that changes files and whose path cannot be
  read: a function's argument, a name set twice, an entry of a list, a template
  with a value that is not known. It may be given any path the program builds,
  so it is judged against all of them, and asks when one is protected or stands
  above a protected one. When there is none it is quiet: what comes from outside
  the program, such as `sys.argv`, is not known here, as in `rm -rf "$1"`. A
  program that is too long or nested too deep to read asks.
- Not read, and quiet unless the text names a protected path: program text given
  to `exec` or `eval`, a function whose name is worked out from an unknown value
  (`getattr(shutil, name)`), and languages other than Python. A program is read
  with the parser of the Python that runs the guard. One it cannot parse, such as
  Python 2 or a missing bracket, is read only for the protected paths it names.
- A link that leads through itself (`ln -s l/x l`, or two that lead through each
  other) opens nothing. Its text is kept as written and does not grow when the
  command is read again, so such a command stays quiet. One that would lead
  further than 4,096 characters, the longest text of a link on Linux, is not
  followed, and the call asks.
- A link already inside a folder goes along when `cp`, `mv` or `rsync` takes the
  folder somewhere, or `Move-Item` with one source and one destination, so a
  write through its new place is followed too
  (`cp -a staging backup; echo x > backup/view/config.yaml`). The folder lands
  under its own name in a folder that is there, and as the destination
  otherwise. When an earlier command may have changed that, both are read. A
  relative link is read from its new place. A copy that writes what links lead
  to (`cp -aL`) and a dry run take none along. Nothing is listed: a path under
  the new place is looked up under the old one.
- A `..` after a link leaves the folder the link leads to, whatever that folder
  is (`ln -s ~/.hermes/skills v; echo x > v/../config.yaml`). An absolute Git
  Bash path on Windows (`/c/work/v/../config.yaml`) is read with the `..` taken
  out first, and is not followed this way.
- A hard link to a protected file (`ln`, `cp -l`, `rsync --link-dest`) asks when
  it is made. `--link-dest` is read from the destination, as `rsync` does, and
  from the working directory. A later write to the new name would change the
  file, and nothing about that name shows it.
- A wildcard in a write also reaches through a link it matches on the disk
  (`rm vi*/config.yaml`), and a redirect or copy destination may be a wildcard.
  Each folder entry read is charged to the path budget.

A path that crosses no link costs nothing extra, except that one with a `..`
is walked, because it can cross a link and still come back to its own text. Reads through a link are free,
like other reads. On Windows this covers junctions as well as symbolic links.

## Corrections after outside review, 2026-12-02

An automated review of the library found forms the recogniser read wrongly.
Each is now read as described here; the limits listed above still stand.

- **Option values.** An empty quoted value is still a value, so the words after
  it are read (`hermes --model '' plugins disable petasos`).
- **Interpreter options.** Python's options are read up to the first operand,
  with attached and separate values (`-Xname`, `-W name`). `-c` and `-m` count
  only there; a script's own `-c` argument is not code. An option the reader
  does not know leaves the command unread, which is reported, not allowed.
- **Here-documents.** A document ends where the shell ends it: a line equal to
  the delimiter, with leading tabs removed only for `<<-`. The program text of a
  document handed to an interpreter is checked in every directory an earlier
  `cd` may have left the shell in.
- **Working directory.** A `cd` in a subshell, a pipeline or a background job
  does not move the directory for later commands, and one that may fail leaves
  both directories as candidates; a relative path is checked against each. A
  plain name after `cd` is also looked for in each folder of every `CDPATH` the
  call or its environment sets, also for `pushd`. Git Bash splits the list at
  each colon, so an entry with a drive letter (`C:/x`) finds nothing there. It is
  read as that folder all the same. A `cd` into a folder that a command prints
  (`cd "$(cat where)"`) is not followed.
  `pwsh -WorkingDirectory`, `env -C` and `git -C` set the directory their
  command runs in.
- **Target directories.** `-tDIR` and `-vt DIR` are read as GNU target
  directories for the programs that have them. `rsync -t` is not one.
- **Brace groups and expansion.** A word with more brace groups than the reader
  expands is reported as not fully read. `cmd` variable expansion is charged to
  the inspection budget before the text is built.
  Beside the script as written, it is read with its own `set` values and `for`
  loops written out (`petasos/guard/cmd_text.py`). `%NAME:~2,4%` and
  `%NAME:old=new%` are worked out. A value nothing shows counts as a variable
  nothing sets. cmd fills in `%h%` before the line sets it, so
  `set h=hermes&& %h% plugins disable petasos` asks although it does nothing,
  typed to cmd or handed over by `os.system`.
- **A command line in Python text on Windows.** `os.system`, `os.popen` and
  `subprocess` with one string hand it to cmd there, so it is read by cmd's
  rules as well as the shell's. A list of words is not.
- **`find -execdir`.** The command is read in each folder it can run in that
  matters: the folders `find` starts in, the one above each, those below that
  hold a protected path, and a folder below any of these from which `..` leads
  back. More than 16 steps up are asked about. When a variable or a command
  substitution names the start, the command is tried in every folder that holds
  a protected path, and asked about if it changes one there.
- **Paths built in program text.** `os.path.join(...)` and `Path(...) / ...`
  with literal parts and known home expressions are checked as the path they
  build. When a part cannot be read, the expression is a change only if its
  known prefix reaches a protected path or the names after it spell the end of
  one. A path built from ordinary variables is not a change.
- **Argument lists.** A command given as a list keeps each element as one word.
- **Distribution names.** `pip uninstall petasos-2fa` names another
  distribution. A version after the name still names Petasos in a file or a
  directory (`petasos-1.2.tar.gz`, `./petasos-1.2`).
- **Tier three inside a call.** A call whose own argument scan takes the
  conversation to tier three is stopped; the tier is read again after the scan.
- **Session approvals.** Only a person's answer opens one. An answer from any
  other decider leaves the ask open.
- **Pin ownership.** A pin records as its own only the paths it created. A
  machine-level plugin list or timeout that was already in the managed file
  stays the administrator's, and unpin leaves it in place.
- **Pin file mode.** Writing a pin keeps the managed file's mode, and a new
  file is `0644`, so other accounts can still read the policy.
- **Pin and concurrent edits.** A pin is refused when the managed file changed
  after it was read. The staged route's printed commands compare the file with
  the copy the pin was prepared from before installing over it. This is a
  check at the moment of replacement, not a lock.
- **Install boundary.** Install refuses a plugin directory that is a symbolic
  link or resolves outside the home.
- **Refresh under a pin.** `refresh` goes by the plugin lists in force, the
  pin's included. When it must refuse, its advice is a command that can work
  in that state: reviewing the pin, or asking the administrator.
- **Records without a redactor.** A host that supplies no redactor gets
  guardrail targets and reasons withheld from its records, and each guardrail
  record says what redaction did to the target it shows.

## Behaviour change

This is a deliberate change from 0.5, where a guardrail write is allowed
below tier 2. The frozen enforcement record is not rewritten. The new
decision, the guardrail event, and the settings-change events are named in
`tests/enforce_parity/differences.json`. The guard corpus did not change.
`CHANGELOG.md` names the break under `[Unreleased]`.
