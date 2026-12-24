# Petasos for Hermes

Petasos is a safety check for a Hermes agent. The install below does three things:

- Before a tool call runs, it looks for commands such as deleting your home folder, overwriting a disk, running a downloaded or encoded script, or sending a well-known key or credential file, such as `.env`, to another machine. A match needs approval first or is blocked.
- It looks for the agent changing its own protection. A change it recognises needs approval or is refused.
- It looks for well-known attack phrases in the web pages and files that tools return, and puts a warning above the text before the agent reads it.

Warning signs add up, and past a limit the conversation's tool calls stop.

It does not check chat messages: an attack pasted or sent into a conversation reaches the agent unchecked. Petasos checks the tool calls that follow and the text those tools return. It also misses attacks worded as ordinary requests, and a harmful call that matches no rule runs. Give the agent only the access its work needs. The [benchmark](https://github.com/Vigil-Harbor/Petasos/blob/master/bench/README.md) shows what it catches and what gets past.

## Install

Install the plugin from this repository's `hermes-plugin/petasos-sdk` folder, then restart Hermes:

```bash
hermes plugins install https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos-sdk --enable --yes-deps
```

Then:

1. Run `hermes petasos doctor`. The first line should say "Protected." If it does not, the report gives the next step. If Hermes does not know the command, run `hermes plugins doctor petasos`; it says why Hermes could not load Petasos.
2. Open the Petasos tab in the Hermes web dashboard (`hermes dashboard`) and choose the agent's job and the strictness. Until you do, Petasos runs with the general job at balanced strictness.

Hermes plans to remove that dashboard. Petasos protects your agent without it: `hermes petasos doctor` says whether you are protected, and these two commands set the job and the strictness:

```bash
hermes petasos config set role coding
hermes petasos config set level strict
```

The jobs are `general`, `coding`, `research`, `support` and `admin`. The strictness is `relaxed`, `balanced` or `strict`.

Two more checks are optional. `hermes petasos scanner add presidio` looks for personal information. `hermes petasos scanner add prompt_guard` looks for reworded attacks with a model from Meta, which will miss some, and needs a Hugging Face account. The scanner setup guide, `docs/usage/scanners.md` in the Petasos repository, covers both.

For terminal commands that Hermes will judge itself, Petasos records what it found and leaves the decision to Hermes, so you are not asked twice.

When a second plugin that checks commands, such as Tirith, asks about the same call, Hermes shows only that plugin's question. Petasos's own question is not shown, so your answer covers both. If you allow it for the session, later calls that plugin would ask about also run without Petasos's question. A call Petasos refuses is still refused.

A change to Petasos's or Hermes's own guardrails, a command Petasos cannot read, and one that sends a key or credential file to another machine still need a yes to Petasos's own question. When Hermes shows the other plugin's question instead, Petasos refuses that call, whatever you answered.

## What Petasos does on your machine

### Network calls to third-party services

- Installing or updating the plugin has Hermes fetch the plugin from GitHub with Git, then download the `petasos` package from PyPI. Adding an optional check downloads that check's packages the same way.
- `hermes petasos scanner add prompt_guard` downloads Meta's gated PromptGuard model from Hugging Face, using your Hugging Face token. It first asks Hugging Face whose token it is, to tell a rejected token from an account without access. The token Hermes stores is sent only to `https://huggingface.co`, never to an `HF_ENDPOINT` mirror.
- `hermes petasos scanner add presidio` downloads a verified spaCy English model from the spaCy project's releases on GitHub.
- Scans under Hermes never download a model, and Petasos sends the commands and text it checks to nobody.
- Hermes does send some commands and scripts. Under its default `smart` approval setting, Hermes passes a flagged terminal command to the model it uses for approvals before a person sees it. In messaging, API and other gateway sessions it does the same with a whole `execute_code` script, flagged or not. Any address or token written in the command or script goes too; Hermes only strips shell comments from some commands. If that model is hosted, this leaves your machine. With Hermes's `approvals.mode` set to `manual`, no model is asked.

### Reads outside the plugin's own data

- The profile's `config.yaml`. Petasos reads it through Hermes and, for doctor, the dashboard tab and `config migrate`, directly. Where an administrator has set machine-level Hermes settings, it reads that `config.yaml` too.
- Hermes's `active_profile` file, to name the right profile in the commands it prints.
- The names of the folders under Hermes's `profiles` folder, so that the other profiles' settings files are guarded too.
- Secrets, only through Hermes's own routes. The running plugin first asks for its own two by name. If one is not set, it asks Hermes for all of the profile's secrets and looks there. Doctor, the dashboard tab and PromptGuard setup always ask for all of them. That can include provider keys and ones an administrator manages. Petasos uses only the ones listed under stored credentials, and never shows, stores or sends the rest. It never opens a `.env` file or a saved login itself.
- The Hugging Face cache, by default `~/.cache/huggingface`, which PromptGuard setup also writes.
- Presidio's model folder, by default `~/.cache/petasos/models`, or `petasos/models` under local application data on Windows. Presidio setup also writes it.

### Shell commands

- Scanner setup starts a child Python process in the plugin's environment to prepare the model. It stops after 30 minutes at most.
- Doctor and the install commands start a short Python process to check that the plugin's environment can load Petasos.
- Adding or removing an optional check has Hermes rebuild its plugin environment, which starts Hermes's own package installer.
- Installing from a source checkout runs `uv build` to build the Petasos wheel.

### Long-running background processes

- Inside the Hermes process the plugin starts one thread that loads the checks (`petasos-init`), one that checks tool calls (`petasos-async`) and, the first time a tool result is scanned, one that scans results (`petasos-ingest`). The last two stay until Hermes stops.
- In the dashboard, the first Try it check starts one more thread (`petasos-trial`), which stays until the dashboard stops.
- Semgrep's engine runs only outside Hermes. Under Hermes, Petasos refuses to turn Semgrep on.

### Stored credentials

- `PETASOS_SESSION_SECRET` signs Petasos's activity records, and `PETASOS_HASH_KEY` is used when personal details are hidden as fingerprints. Both are optional, held by Hermes, set in Hermes's settings form for Petasos, and never shown back.
- `HF_TOKEN` is optional and is Hermes's own Hugging Face provider key. Petasos declares it so Hermes's settings form can set it, and setting or clearing it there changes that provider key too. One token can serve both when it has read access to the gated model and its account has accepted the model's license. Petasos uses it only for the PromptGuard download, and its own dashboard never writes it.

### Hermes's secret-scope fallback

When one of its two secrets is not set, or when Hermes serves several profiles from one process and has no secret scope bound for a read (a background read, for example), Petasos reads them with Hermes's `build_profile_secret_scope` for the profile it registered in. It never reads another profile's secrets.

### Telemetry

None. Petasos reports nothing about you or your use of it.
