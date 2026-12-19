# Petasos for Hermes

Petasos checks what a Hermes agent reads and does. It looks at the text tools hand back to the agent, at the tool calls the agent makes, and at personal details and secrets leaving the conversation. Depending on the settings, it lets a tool call through, asks a person first, or blocks it, and it marks risky tool output before the agent sees it. Warning signs add up over a conversation, so a run of small signs can lead to a block.

Petasos detects known kinds of attack, described here only in general terms: instructions hidden in web pages or files, attempts to switch off the agent's own protection, destructive commands, and private data on its way out. It does not make an agent safe to hand anything to, so give the agent only the access its work needs.

## Install

Install the plugin from this repository's `hermes-plugin/petasos` folder, then restart Hermes:

```bash
hermes plugins install https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos --enable --yes-deps
```

Open the Petasos tab in Hermes's dashboard and choose the agent's job and the strictness. `hermes petasos doctor` reports anything missing and the next step. Two optional checks, a personal-information check and a model-based check from Meta, are added with `hermes petasos scanner add presidio` and `hermes petasos scanner add prompt_guard`. The scanner setup guide, `docs/usage/scanners.md` in the Petasos repository, covers both.

## What Petasos does on your machine

### Network calls to third-party services

- `hermes petasos scanner add prompt_guard` downloads Meta's gated PromptGuard model from Hugging Face, using your Hugging Face token. The token Hermes stores is sent only to `https://huggingface.co`, never to an `HF_ENDPOINT` mirror.
- `hermes petasos scanner add presidio` downloads a verified spaCy English model from the spaCy project's releases on GitHub.
- Scans under Hermes never download a model.

### Reads outside the plugin's own data

- Hermes's settings for this profile, and the secrets Petasos declares, read only through Hermes's own routes. Petasos never opens a `.env` file or a saved login.
- The Hugging Face cache, by default `~/.cache/huggingface`, which PromptGuard setup also writes.
- Presidio's model folder, by default `~/.cache/petasos/models`, or `petasos/models` under local application data on Windows.

### Shell commands

- Scanner setup starts a child Python process in the plugin's environment to prepare the model. It stops after 30 minutes at most.
- Doctor and the install commands start a short Python process to check that the plugin's environment can load Petasos.
- Installing from a source checkout runs `uv build` to build the Petasos wheel.

### Long-running background processes

- Inside the Hermes process the plugin starts one thread that loads the checks (`petasos-init`), one that checks tool calls (`petasos-async`) and, the first time a tool result is scanned, one that scans results (`petasos-ingest`). The last two stay until Hermes stops.
- Semgrep's engine runs only outside Hermes. Under Hermes, Petasos refuses to turn Semgrep on.

### Stored credentials

- `PETASOS_SESSION_SECRET` signs Petasos's activity records, and `PETASOS_HASH_KEY` is used when personal details are hidden as fingerprints. Both are optional, held by Hermes, set in Hermes's settings form for Petasos, and never shown back.
- `HF_TOKEN` is optional and is Hermes's own Hugging Face provider key. Petasos declares it so Hermes's settings form can set it, and setting or clearing it there changes that provider key too. One token can serve both when it has read access to the gated model and its account has accepted the model's license. Petasos uses it only for the PromptGuard download, and its own dashboard never writes it.

### Hermes's secret-scope fallback

When Hermes serves several profiles from one process and has no secret scope bound for a read (a background read, for example), Petasos reads its two secrets with Hermes's `build_profile_secret_scope` for the profile it registered in. It never reads another profile's secrets.

### Telemetry

None. Petasos reports nothing about you or your use of it.
