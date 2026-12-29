# Upgrading from Petasos 0.5

Hermes now installs Petasos for you, and the settings moved. Hermes will not install over a hand-copied 0.5 plugin, and Petasos 0.6 does not read the old `petasos:` section of `config.yaml`. Until you convert that section, 0.6 runs with its usual settings, which may be looser than yours.

Using Petasos as a Python library without Hermes? Go to [library changes](#library-changes).

## Before you start

- Check that [Petasos 0.6.0 is on PyPI](https://pypi.org/project/petasos/). These steps need it: the 0.5.0 package cannot run the new plugin. Until it is there, stay on 0.5.
- Update Hermes to 0.23.1 or newer.
- Stop Hermes. The agent has no Petasos protection between removing the old plugin and starting Hermes again.
- If you edited the old plugin's files, copy them somewhere outside Hermes's `plugins` folder. Removing the plugin deletes them.

## Move one Hermes profile

Run these in your own terminal. For a named profile, put `--profile NAME` straight after `hermes` in every command, and repeat the steps for each profile that had Petasos. Upgrade them all before you start Hermes again. The profiles share one Petasos package, so once the first is upgraded, a profile that still has the 0.5 plugin is not checked at all.

1. Remove the old plugin. Your `petasos:` settings stay in `config.yaml`.

   ```bash
   hermes plugins remove petasos
   ```

2. Install the new one.

   ```bash
   hermes plugins install https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos --enable --yes-deps
   ```

3. See what your old settings become. This changes nothing. Read the notes: they list anything that is not carried over.

   ```bash
   hermes petasos config migrate
   ```

4. Store them.

   ```bash
   hermes petasos config migrate --write
   ```

   If a value cannot be used, the command says which and stores nothing. Correct or remove that value in the old `petasos:` block, then run the command again. If the block holds a setting this version does not know, or a session secret or hash key that is saved nowhere else, the command lists it and stores nothing. Save the secret where the note says, or add `--proceed` after `--write` to store everything else. `host_id` is listed as well but does not stop the command: Hermes supplies its own now, and nothing you had depends on the old value. Settings you have already changed in the new version are kept.

5. Open the profile's `config.yaml` and delete the old `petasos:` block. Leave the `plugins:` block as it is.

6. If you used Presidio or PromptGuard, add them again now with `hermes petasos scanner add presidio` or `hermes petasos scanner add prompt_guard`. The new plugin comes without them. PromptGuard files already in the Hugging Face cache are checked and reused. If one is missing, and a 0.5 cache can lack `special_tokens_map.json`, setup downloads it and needs a Hugging Face token. A saved `hf auth login` is no longer read. See [scanner setup](scanners.md).

7. Check the result.

   ```bash
   hermes petasos doctor
   ```

   A check you added in step 6 should not be listed as "not installed". If another profile still has the 0.5 plugin, doctor names it with the command that upgrades it, and does not end in an all-clear.

8. Start Hermes.

`PETASOS_SESSION_SECRET` and `PETASOS_HASH_KEY` keep their names and stay where they are.

## What does not carry over

- **Older console history.** `petasos-scan-history.jsonl` stays on disk, but the tab's Activity page does not show it.
- **`PETASOS_AUDIT_FINDING=1`.** Petasos no longer reads it. If a script that starts Hermes sets it, run `hermes petasos config set audit.emit_findings true` to keep a log line for each finding.

## What replaces what

| In 0.5 | Now |
|---|---|
| The standalone console, `petasos-console`, the `console` extra | A Petasos tab in the Hermes web dashboard (`hermes dashboard`). Hermes plans to remove that dashboard; Petasos protects your agent without it, and `hermes petasos doctor` says whether you are protected. Stop any scheduled task or service that starts `petasos-console`; `PETASOS_CONSOLE_TOKEN` is no longer read. |
| A copy of the console in Hermes's own `plugins` folder | The same tab. Delete the copy. |
| The plugin folder copied from `docs/deployment/reference_plugin` | The install command above. |
| `verify.py` | `hermes petasos doctor` |
| Profiles (`profile_name`) | A [job](jobs-and-strictness.md). `code_generation` is now `coding` and `customer_service` is `support`. `general`, `research` and `admin` keep their names. |
| The console's strength presets | Strictness: relaxed, balanced or strict. |
| The flat `petasos:` section in `config.yaml` | Settings held by Hermes under `plugins.entries.petasos.settings`, changed in the tab or with `hermes petasos config set`. |
| LLM Guard and LlamaFirewall | PromptGuard, for injection. The built-in check finds invisible characters, keys and tokens in place of LLM Guard's. |
| License keys, `PETASOS_LICENSE_KEY` | Nothing. Every feature was and is free. |

Some things have no replacement: LLM Guard's toxicity and topic detectors, LlamaFirewall's alignment check and CodeShield, the console's list of past refusals, and editing one profile from another profile's dashboard. The full list of console features is in [console retirement](../architecture/console-retirement.md).

## What behaves differently

- **The general job asks.** It used to block a risky tool call. It now asks a person when one is there, and blocks when nobody is. Settings converted from the old `general` profile keep blocking until you change `tools.dangerous_posture`.
- **Petasos watches for an agent changing its own protection.** A recognised change to Petasos's or Hermes's guardrails needs your approval, or is refused in the customer support job. See [guardrail integrity](guardrail-integrity.md).
- **Petasos asks before commands it recognises as running text it cannot see**, such as `bash -c "$BUILD"`. When nobody can be asked, it blocks them. Look for such commands in the skills and prompts of jobs that run without you. It does not recognise every one: `sh job.sh` goes through when an earlier call wrote `job.sh`.
- **Petasos asks before a command sends a well-known key or credential file to another machine**, such as `scp .env host:`. It goes by the file's name, folder or link and does not look inside. When nobody can be asked, it blocks the command. Look for one in jobs that run without you. When Hermes judges the command itself, as it does `curl -d @.env`, Petasos leaves it to Hermes, whose approval model can let it through without asking you.
- **Under Hermes, scans never download a model.** `scanner add` downloads it once and checks it. A library program still downloads on first use unless you pass `BuildContext(allow_model_download=False)` to [`compose`](#building-the-scanners).
- **Semgrep does not run inside Hermes.** It is still available to library applications.

## Library changes

`pip install petasos` still has no third-party dependencies. `petasos[all]` is Presidio and PromptGuard. The `console`, `llm-guard` and `llamafirewall` extras and the `petasos-console` command are gone.

Run your program once with `python -W default::DeprecationWarning`. Petasos names each old import that still works and gives the new one. An old setting, a removed method, a `profile=` argument, or a name removed from `petasos` or `petasos.scanners` raises an error that says what to write instead.

These do not explain themselves, so search your code for them:

- a [module that is gone](#modules-that-are-gone)
- `TIER3_FLOOR` or `SyntacticRule` imported from its old place
- `from petasos import normalize`

The last two are under [names that moved](#names-that-moved).

### Settings

Settings are a tree now. Build one with `resolve`:

```python
from petasos import Pipeline, resolve

config = resolve(
    {
        "role": "coding",
        "level": "strict",
        "overrides": {"escalation": {"tier1": 12.0}},
    }
).config
pipeline = Pipeline(config=config)
```

To convert a whole 0.5 configuration, pass it to `migrate` and read the notes, which list what is not carried over. `migrate` never copies a secret:

```python
from petasos import resolve
from petasos.config.migrate import migrate

old = {"profile_name": "code_generation", "tier1_threshold": 12.0}
result = migrate(old)
print(result.notes)
config = resolve(result.settings).config
```

Petasos reads `PETASOS_HASH_KEY` and `PETASOS_SESSION_SECRET` under Hermes. A `Pipeline` you build yourself reads neither, so pass the values: `Pipeline(config=config, secrets=Secrets(hash_key=my_key))`. `session_secret` takes bytes, so decode a stored base64 value first. Without a hash key, a config with `anonymize` on and `redaction_mode` set to `hash` raises `ValueError`.

| In 0.5 | Now |
|---|---|
| `PetasosConfig(tier1_threshold=...)`, flat | `resolve`, as above. The error for an old name gives the new form. |
| `config.tier1_threshold` | `config.escalation.tier1`, and so on for each group. The [settings reference](../reference/settings.md) lists them. |
| `PetasosConfig.from_dict`, `to_dict`, `copy` | `from_mapping(PetasosConfig, data)` and `to_mapping(config)` from `petasos.config`. A config cannot be changed after it is built, so it needs no copy. |
| `session_secret` and `hash_key` as config fields | `Secrets(session_secret=..., hash_key=...)`, passed to `Pipeline` as `secrets`. A session secret also needs `host_id`. |
| `profile=` on `Pipeline`, `inspect` and `ToolCallGuard` | Pass the config of a role: `Pipeline(config=resolve({"role": "coding"}).config)`. A pipeline has one config, so build one pipeline for each role you use. |

### Profiles

A built-in profile is now a role: `resolve({"role": "coding"}).config`. The roles are `general`, `coding`, `research`, `support` and `admin`. No function lists them, so a settings picker needs those five names written in.

A profile of your own, which 0.5 took as a dictionary, becomes `overrides` on a role. `ProfileResolver().resolve({"confidence_floor": 0.8})` is now:

```python
from petasos import resolve

config = resolve(
    {
        "role": "general",
        "overrides": {
            "rules": {"confidence_floor": 0.8},
            "tools": {"dangerous_posture": "block"},
        },
    }
).config
```

The `dangerous_posture` line keeps the old `general` behaviour, which blocked a risky tool call. Leave it out to have a person asked.

| Key in a 0.5 profile | Under `overrides` |
|---|---|
| `suppress_rules` | `rules.suppress` |
| `severity_overrides` | `rules.severity_overrides` |
| `confidence_floor` | `rules.confidence_floor` |
| `injection_floor_scope` | `rules.injection_floor_scope` |
| `tier_thresholds` | `escalation.tier1`, `escalation.tier2`, `escalation.tier3` |
| `pii_entities_extra` | `scanners.presidio.entities_extra` |
| `tool_exempt_list` | `tools.exempt` |
| `tool_alias_map` | `tools.aliases` |
| `dangerous_tool_posture` | `tools.dangerous_posture` |

A list you give replaces the role's list.

### Building the scanners

`build_scanners(config)` returned a pair. `compose` takes a second argument and returns one object, which cannot be unpacked:

```python
from petasos import Pipeline, resolve
from petasos.scanners.registry import BuildContext, compose

config = resolve({"role": "coding"}).config
composition = compose(config, BuildContext())
pipeline = Pipeline(composition.scanners, config=config)
for status in composition.statuses:
    print(status.id, status.state, status.reason)
```

`ScannerBuildStatus` and `ScannerOutcome` are gone with it. Each status is a `ScannerStatus` from the same module:

| In 0.5 | Now |
|---|---|
| `status.scanner_id`, `status.display_name` | `status.id`, `status.label` |
| `status.outcome` | `status.state`: `active`, `unavailable`, `not_installed` or `off` |
| `semgrep_lifecycle=`, `semgrep_scheduling_key=` on `build_scanners` | The same names on `BuildContext` |

### Names that moved

These still import from `petasos` with a warning. That will stop in a later release.

| Name | Import it from |
|---|---|
| `Alert`, `AuditEvent`, `NormalizedText` | `petasos.model` |
| `CoverageSpan`, `ScanCoverage` | `petasos.coverage` |
| `AlertManager`, `AuditEmitter`, `FrequencyTracker`, `FrequencyUpdateResult`, `LineageRegistry`, `SessionToken`, `max_tier` | `petasos.session` |
| `SessionTaintStore` | `petasos.session.taint` |
| `GuardResult`, `ToolCallGuard` | `petasos.guard` |
| `IngestionScanResult`, `scan_ingestion_result` | `petasos.pipeline.ingest` |
| `format_block_message`, `format_content_block`, `format_pipeline_block_message`, `format_result_notice`, `shorten_rule_id` | `petasos.enforce.messages` |
| `RULE_TAXONOMY` | `petasos.scanners.minimal` |
| `SemgrepScanner`, `SemgrepLifecycleOwner`, `SemgrepCloseResult`, `SemgrepCleanupError`, `close_semgrep_runtime` | `petasos.scanners.semgrep` |

`from petasos import normalize` gives no warning when it is imported. It now gives a module, which warns only when you call it and cannot be sent to another process. Write `from petasos.normalize import normalize`.

`merge_findings` still imports from `petasos.pipeline`, with a warning. Import it from `petasos.pipeline.findings`.

These moved with no warning, and the old import fails:

| In 0.5 | Now |
|---|---|
| `from petasos.config import TIER3_FLOOR` | `from petasos.config.floors import TIER3_FLOOR` |
| `from petasos.scanners.minimal import SyntacticRule` | `from petasos.scanners.minimal.taxonomy import SyntacticRule` |

If you wrote your own code around `ToolCallGuard`, look at `Enforcer` first: it does that work. [Library use](library.md) shows it.

### Names that are gone

| In 0.5 | Now |
|---|---|
| `ProfileResolver`, `ResolvedProfile` | `resolve`: see [profiles](#profiles) |
| `Pipeline.default_profile` | No replacement. Keep the role you passed to `resolve`. |
| `Pipeline.list_profiles`, `ProfileResolver.list_profiles` | No replacement. The five roles are listed under [profiles](#profiles). |
| `TierThresholds` | `escalation.tier1`, `escalation.tier2` and `escalation.tier3` in the settings |
| `LicenseClaims`, `LicenseState`, `LicenseValidator`, `validate_license`, `Pipeline.activate`, `Pipeline.deactivate` | Delete the call. No feature needs a license. |
| `build_scanners`, `ScannerBuildStatus`, `ScannerOutcome` | `compose`: see [building the scanners](#building-the-scanners) |
| `LlmGuardScanner`, `LlamaFirewallScanner` | `PromptGuardScanner`, for injection. The built-in check finds invisible characters, keys and tokens in place of LLM Guard's. |

### Modules that are gone

Importing one of these fails with Python's ordinary "No module named" error, so search your code for them:

- `petasos._types`, `petasos._coverage`, `petasos._limits`, `petasos.console`
- `petasos.session.guard`, `.ingest`, `.formatting`, `.license`, `.profiles`
- `petasos.scanners.bootstrap`, `.llm_guard`, `.llama_firewall`

The tables above cover the names 0.5 exported from its packages. Constants and helpers inside these modules were internal, and some are gone. The root package's own exports are listed in [library use](library.md#public-imports), and the [changelog](../../CHANGELOG.md) has the rest of the moves.
