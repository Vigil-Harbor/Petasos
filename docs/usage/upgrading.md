# Upgrading from Petasos 0.5

Hermes now installs Petasos for you, and the settings moved. Hermes will not install over a hand-copied 0.5 plugin, and Petasos 0.6 does not read the old `petasos:` section of `config.yaml`. Until you convert that section, 0.6 runs with its usual settings, which may be looser than yours.

Using Petasos as a Python library without Hermes? Go to [library changes](#library-changes).

## Before you start

- Check that [Petasos 0.6.0 is on PyPI](https://pypi.org/project/petasos/). These steps need it: the 0.5.0 package cannot run the new plugin. Until it is there, stay on 0.5.
- Update Hermes to 0.23.1 or newer.
- Stop Hermes. The agent has no Petasos protection between removing the old plugin and starting Hermes again.
- If you edited the old plugin's files, copy them somewhere outside Hermes's `plugins` folder. Removing the plugin deletes them.

## Move one Hermes profile

Run these in your own terminal. For a named profile, put `--profile NAME` straight after `hermes` in every command, and repeat the steps for each profile that had Petasos.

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

   If a value cannot be used, the command says which and stores nothing. Correct or remove that value in the old `petasos:` block, then run the command again.

5. Open the profile's `config.yaml` and delete the old `petasos:` block. Leave the `plugins:` block as it is.

6. If you used Presidio or PromptGuard, add them again now with `hermes petasos scanner add presidio` or `hermes petasos scanner add prompt_guard`. The new plugin comes without them. PromptGuard files already in the Hugging Face cache are checked and reused. If one is missing, and a 0.5 cache can lack `special_tokens_map.json`, setup downloads it and needs a Hugging Face token. A saved `hf auth login` is no longer read. See [scanner setup](scanners.md).

7. Check the result.

   ```bash
   hermes petasos doctor
   ```

   A check you added in step 6 should not be listed as "not installed".

8. Start Hermes.

`PETASOS_SESSION_SECRET` and `PETASOS_HASH_KEY` keep their names and stay where they are.

## What does not carry over

- **Older console history.** `petasos-scan-history.jsonl` stays on disk, but the tab's Activity page does not show it.
- **`PETASOS_AUDIT_FINDING=1`.** Petasos no longer reads it. If a script that starts Hermes sets it, run `hermes petasos config set audit.emit_findings true` to keep a log line for each finding.

## What replaces what

| In 0.5 | Now |
|---|---|
| The standalone console, `petasos-console`, the `console` extra | The Petasos tab in Hermes's dashboard. Stop any scheduled task or service that starts `petasos-console`; `PETASOS_CONSOLE_TOKEN` is no longer read. |
| A copy of the console in Hermes's own `plugins` folder | The same tab. Delete the copy. |
| The plugin folder copied from `docs/deployment/reference_plugin` | The install command above. |
| `verify.py` | `hermes petasos doctor` |
| Profiles (`profile_name`) | A [job](jobs-and-strictness.md). `code_generation` is now `coding` and `customer_service` is `support`. `general`, `research` and `admin` keep their names. |
| The console's strength presets | Strictness: relaxed, balanced or strict. |
| The flat `petasos:` section in `config.yaml` | Settings held by Hermes under `plugins.entries.petasos.settings`, changed in the tab or with `hermes petasos config set`. |
| LLM Guard and LlamaFirewall | PromptGuard, for injection only. |
| License keys, `PETASOS_LICENSE_KEY` | Nothing. Every feature was and is free. |

Some things have no replacement: LLM Guard's toxicity, topic and secret detectors, LlamaFirewall's alignment check and CodeShield, the console's list of past refusals, and editing one profile from another profile's dashboard. The full list of console features is in [console retirement](../architecture/console-retirement.md).

## What behaves differently

- **The general job asks.** It used to block a risky tool call. It now asks a person when one is there, and blocks when nobody is. Settings converted from the old `general` profile keep blocking until you change `tools.dangerous_posture`.
- **Petasos watches for an agent changing its own protection.** A recognised change to Petasos's or Hermes's guardrails needs your approval, or is refused in the customer support job. See [guardrail integrity](guardrail-integrity.md).
- **Scans never download a model.** `scanner add` downloads it once and checks it.
- **Semgrep does not run inside Hermes.** It is still available to library applications.

## Library changes

`pip install petasos` still has no third-party dependencies. `petasos[all]` is Presidio and PromptGuard. The `console`, `llm-guard` and `llamafirewall` extras are gone.

| In 0.5 | Now |
|---|---|
| `PetasosConfig(fail_mode=..., tier1_threshold=...)`, flat | A tree. Build it with `resolve({"role": "coding", "level": "strict", "overrides": {...}}).config`. |
| `ProfileResolver`, `profile=` on `Pipeline` and `inspect` | `resolve` with a role. A pipeline is bound to one config. |
| `session_secret` and `hash_key` as config fields | `Secrets`, passed beside the config. |
| `ToolCallGuard` with your own glue | `Enforcer`, or `petasos.guard.guard.ToolCallGuard`. |
| `build_scanners` | `compose` in `petasos.scanners.registry` |
| `LlmGuardScanner`, `LlamaFirewallScanner` | `PromptGuardScanner`, for injection only |
| `Pipeline.activate`, `LicenseValidator` | Removed |

The root package exports the [names listed in library use](library.md#public-imports). Everything else moved to the module that owns it; the [changelog](../../CHANGELOG.md) has the table of old and new import paths.
