# Scanner setup

The built-in syntactic check runs without optional packages. Optional checks add detection; installing Petasos alone does not supply their models. The [generated scanner reference](../reference/scanners.md) names each check, what it looks for, its extra and its initial enablement. The [settings reference](../reference/settings.md) describes enablement choices and restart requirements.

## In Hermes

Use Overview's Checks panel or `hermes petasos doctor` to see what is running and what is missing. Follow the command the report provides. `hermes petasos scanner add prompt_guard` adds the model-based injection check's packages; `hermes petasos scanner add presidio` adds the personal-information check's packages. Both update the plugin's dependency list and ask Hermes to rebuild its environment. Presidio then prepares its English model using the new environment's Python. If setup cannot finish, it prints what is still needed and the command to retry. Adding a scanner that is already listed leaves the list alone, lets Hermes finish an environment that an earlier attempt did not build, and runs preparation. Restart Hermes after a successful add.

PromptGuard requires acceptance of the terms for [Meta's PromptGuard model](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M) and a Hugging Face token for its download, or a cached copy. Presidio needs no account or key: its verified model is fetched during setup, never during a Hermes scan. An interrupted download resumes when you run `hermes petasos scanner add presidio` again. Check doctor again after restarting.

A check configured to run when installed is left out when its backend reports that it is absent. A required check that is absent, or an installed check that fails to load, remains an erroring participant: the configured failure policy applies. Disabling a check leaves it out deliberately. Use Settings to change enablement; removing packages and changing enablement are separate actions.

Semgrep cannot run inside Hermes because the adapter does not own its engine lifecycle. The form and commands refuse to turn it on or add it. A hand-written request for it still produces an unavailable check. Follow doctor's repair command, `hermes petasos config set scanners.semgrep.enabled off`.

## In a library application

Install the extra named by the [registry reference](../reference/scanners.md) in the application's Python environment. `compose` in `petasos.scanners.registry` builds scanners from a config tree; pass its scanner tuple to `Pipeline`. Construct a custom scanner directly and pass it to the pipeline if it is outside the registry.

Run `petasos scanner prepare presidio` in that application's Python environment to prepare the same verified English model. The command returns 0 when ready, or 2 with the remaining step; `--json` adds a machine-readable state. Scanners with no prepare step need no additional preparation through this command. PromptGuard's download prerequisites remain separate.

The model lives outside Python environments in `~/.cache/petasos/models`, or `petasos/models` under local application data on Windows. Set `PETASOS_MODEL_DIR` to move it, and keep that variable available to both setup and the running application. Rebuilding Hermes's environment does not remove the model. Removing the scanner keeps it too. Library applications use a prepared model when present and otherwise retain Presidio's normal model-loading behaviour. See [model verification](../deployment/scanners.md) for supported spaCy versions and checksums.

Semgrep requires an explicit lifecycle owner and separately installed engine. See [Semgrep deployment](../deployment/semgrep.md). See [library use](library.md) for the application boundary.
