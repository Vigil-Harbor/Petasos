# Scanner setup

The built-in syntactic check runs without optional packages. It looks for known attack phrases, disguised text and dangerous commands; an attack worded as an ordinary request gets past it. The [benchmark](../../bench/README.md) measures the built-in check, alone and with Presidio, on public attacks and ordinary text; PromptGuard has not been measured. Under Hermes no check reads chat messages, only tool calls and what tools return. Optional checks add detection; installing Petasos alone does not supply their models. The [generated scanner reference](../reference/scanners.md) names each check, what it looks for, its extra and its initial enablement. The [settings reference](../reference/settings.md) describes enablement choices and restart requirements.

## In Hermes

Use Overview's Checks panel or `hermes petasos doctor` to see what is running and what is missing. Follow the command the report provides. `hermes petasos scanner add prompt_guard` adds the model-based injection check's packages; `hermes petasos scanner add presidio` adds the personal-information check's packages. Both update the plugin's dependency list and ask Hermes to rebuild its environment. Each then prepares its model using the new environment's Python. If setup cannot finish, it prints what is still needed and the command to retry. Adding a scanner that is already listed leaves the list alone, lets Hermes finish an environment that an earlier attempt did not build, and runs preparation. Restart Hermes after a successful add.

PromptGuard's model, about 1.1 GB, comes from Meta through Hugging Face, which will not send it until two things are done:

1. With a Hugging Face account, open [Meta's PromptGuard model page](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M), fill in the access form and accept the terms. The form asks for your name, date of birth, country and affiliation. Meta approves each request, so access may not be immediate.
2. Create a [token](https://huggingface.co/settings/tokens) for that account. A classic read token needs nothing more; a fine-grained token also needs read access to public gated repositories among its permissions.

Then run the add command in a terminal: it asks for the token without echo and uses it once without saving it. Under Hermes it can instead use Hermes's `HF_TOKEN`, the same key as Hermes's Hugging Face provider; Petasos declares it as an optional secret, so Hermes's settings form for Petasos can set it, and setting or clearing it there changes the provider key too. One token can serve both when it has inference access and read access to the gated model, and its account has accepted the model's license. A saved Hub login (`hf auth login`) is not used; without a token and a terminal the command exits 2 immediately with the remaining step. A complete cached copy of the model needs neither step. If the token is rejected, the sentence names its source. If the account has no access yet, the sentence names the model page: submit the form there, or wait for a submitted request to be approved, then run the same command again.

Presidio needs no account or key: its verified model is fetched during setup, never during a Hermes scan. Hermes scans never download either model, even when a token is present. Run the same add command again after an interruption to resume setup; completed verified files are reused, while partial-file resume depends on the Hub version. Check doctor again after restarting.

Between installing a check's packages and finishing its model, Petasos cannot run that check. Under the default failure policy it then asks a person before a tool call that changes something, or blocks the call, depending on the job. Doctor says which. Reading tools still run. An approval for the session stops further questions about the missing model in that session, and a standing approval stops them until you withdraw it; the other checks still run. Finish the setup, or remove the check you were adding: `hermes petasos scanner remove presidio` or `hermes petasos scanner remove prompt_guard`.

A check configured to run when installed is left out when its backend reports that it is absent. A required check that is absent, or an installed check that fails to load, remains an erroring participant: the configured failure policy applies. Disabling a check leaves it out deliberately. Use Settings to change enablement; removing packages and changing enablement are separate actions.

Semgrep cannot run inside Hermes because the adapter does not own its engine lifecycle. The form and commands refuse to turn it on or add it. A hand-written request for it still produces an unavailable check. Follow doctor's repair command, `hermes petasos config set scanners.semgrep.enabled off`.

## In a library application

Install the extra named by the [registry reference](../reference/scanners.md) in the application's Python environment. `compose` in `petasos.scanners.registry` builds scanners from a config tree; pass its scanner tuple to `Pipeline`. Construct a custom scanner directly and pass it to the pipeline if it is outside the registry.

Run `petasos scanner prepare presidio` or `petasos scanner prepare prompt_guard` in that application's Python environment to prepare the corresponding verified model. The command returns 0 when ready, or 2 with the remaining step; `--json` adds a machine-readable state. Scanners with no prepare step need no additional preparation through this command. PromptGuard takes its token from `HF_TOKEN`, then `HUGGING_FACE_HUB_TOKEN`, then the terminal prompt described above. A saved Hub login is not used: if you only ran `hf auth login`, set `HF_TOKEN` or paste the token at the prompt.

Presidio's model lives outside Python environments in `~/.cache/petasos/models`, or `petasos/models` under local application data on Windows. Set `PETASOS_MODEL_DIR` to move it, and keep that variable available to both setup and the running application. Rebuilding Hermes's environment does not remove the model. Removing the scanner keeps it too. Library applications use a prepared model when present and otherwise retain Presidio's normal model-loading behaviour. See [model verification](../deployment/scanners.md) for supported spaCy versions and checksums.

PromptGuard stays in the Hub cache (`HF_HUB_CACHE`, otherwise `$HF_HOME/hub`, default `~/.cache/huggingface/hub`). Keep the same cache available to setup and scans. A library composition retains automatic downloads by default; pass `BuildContext(allow_model_download=False)` to require explicit preparation.

Semgrep requires an explicit lifecycle owner and separately installed engine. See [Semgrep deployment](../deployment/semgrep.md). See [library use](library.md) for the application boundary.
