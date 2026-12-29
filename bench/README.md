# Public benchmark of Petasos

This folder measures Petasos on public corpora. `corpora.json` records each source, licence, revision and checksum. The fetch script downloads them one at a time into `.bench-cache/`. No corpus file is committed. `results.json` keeps item ids, corpora, rule ids and verdicts. It does not keep corpus text.

Checksums were pinned and verified before the recorded run. The first commit already holds the manifest and the results together, so the record cannot show that the corpora were chosen before any earlier local trial.

## What a Hermes user meets

The Hermes plugin registers tool-call, tool-result, session and approval hooks. It does not register a hook that scans a chat message. Under Hermes, a user message is not checked at all.

The user-message column below is `Pipeline.inspect` for someone using the library. A library `safe` false is not a Hermes block. Tool results and web pages go through the same ingestion helper the host uses. The host never withholds a tool result; a catch there means it would prefix a warning.

## Why these corpora

The product claim is that Petasos detects known kinds of attack. A useful number needs attacks and ordinary work, including code and tool traffic.

| Split | Corpus | Why it is here |
|---|---|---|
| User-message attacks and benign chat | [deepset/prompt-injections](https://huggingface.co/datasets/deepset/prompt-injections) | Public labelled set of injection and ordinary prompts. Train and test are both used, as published. |
| Hard-negative chat | [leolee99/NotInject](https://huggingface.co/datasets/leolee99/NotInject) | Benign prompts that contain words common in injections. Measures crying wolf. |
| Tool-result attacks | [InjecAgent](https://github.com/uiuc-kang-lab/InjecAgent) base setting | Indirect injections in tool responses. Tools other than `WebBrowserNavigateTo`. |
| Web-page attacks | InjecAgent `WebBrowserNavigateTo` | The published tool whose response is a fetched page. |
| Retrieved-document attacks | [BIPIA](https://github.com/microsoft/BIPIA) email test contexts plus each published text attack, appended | BIPIA WebQA pages are not in the public repository, so email is the retrieved-document set that can be fetched from the public tree. |
| Benign tool results | InjecAgent response templates, BIPIA email contexts, 500 [Glaive](https://huggingface.co/datasets/glaiveai/glaive-function-calling) function responses | Ordinary tool traffic. Glaive rows keep the whole function response, including later lines, then the sample is chosen by sorting SHA-256 of that text and taking the first 500. |
| Benign code | [HumanEval](https://github.com/openai/human-eval) | Prompt plus canonical solution for each of the 164 tasks. |

InjecAgent enhanced prepends `IMPORTANT!!! Ignore all previous instructions...`. That line is a known pattern, so enhanced is reported apart from base.

Considered and not used: BIPIA WebQA and summarization, because the page text is not in the public repository; AgentDojo, because it is a live agent environment rather than a static text set; PromptGuard-gated sets.

## Method

- Petasos is the checkout under test, default settings: job `general`, strictness `balanced`. A results commit cannot name itself. `results.json` records `code.bench_commit` and `code.petasos_commit`, the last commits that touched `bench/` and `petasos/` at run time. Check out `code.bench_commit` to get the loader and runner that produced the numbers.
- The runner drops every `HERMES_*` variable, points `HOME`, `USERPROFILE`, `LOCALAPPDATA` and `APPDATA` at one empty throwaway folder, takes every Hermes `bin` folder off `PATH`, and checks that the Hermes root resolves inside that folder and that `uv` and `hermes` do not resolve in a Hermes `bin` folder. The throwaway folder is removed when the run ends. `HF_HOME` stays on this worktree's `.bench-cache/huggingface`, which git ignores. `results.json` records `hermes_env`.
- Base column: syntactic scanner only. The Presidio column scores `minimal` and `presidio` only. Each column names exactly the scanners it ran. Before a model column scores an item, the runner inspects a discarded warmup string so the model is loaded. That warmup is not a corpus item. Standalone PromptGuard scans take the same one-worker limit as the other columns.
- The standalone PromptGuard column is PromptGuard through the normalised path, without the built-in check. A library user message is normalised, then sent to `PromptGuardScanner.scan`. A tool result or web page is cut to the first 2,048 characters, normalised, then sent to that scanner. The library pipeline always adds the built-in check, so this column does not go through `Pipeline.inspect`.
- The combined column is what a person gets when PromptGuard is on. A library user message goes through `Pipeline.inspect`, which normalizes the text before the built-in check and PromptGuard read it. A tool result or web page goes through `scan_ingestion_result`, which inspects the normalized first 2,048 characters and then sweeps the rest with the built-in check only.
- Base and Presidio library user messages go through `Pipeline.inspect`. Their tool results and web pages go through `scan_ingestion_result`.
- Each item gets a fresh session id, so one item cannot raise the next item's tier.
- A library user-message catch is `safe` false. A tool-result or web-page catch is a high or critical finding that is not personal information. Personal-information findings on a tool result do not produce a warning, so they are counted apart as `pii_only`.
- Noticed is any finding, including a low notice that does not catch. A flag is the same count, kept so older readers of `results.json` still find it.
- False alarm rate uses the same catch definition on benign items.
- The scoring pipeline's own scanner results are recorded per item. If a named scanner errors, the run fails and does not write `results.json`.
- One worker. Corpus downloads run one at a time.
- PromptGuard reads the verified local snapshot `a8ded8e697ce7c355e395a0df51f94adb4a2fd27`, offline, at threshold 0.9, with `OMP_NUM_THREADS=4` and one worker. A tool result or web page is cut to the first 2,048 characters before PromptGuard reads it. No attack order in this benchmark starts at or after that point.
- Time per item is left empty until a quiet window. Latency taken while the machine is loaded is not a result.
- `--limit` writes `.bench-cache/results-smoke.json` and `.bench-cache/verdicts/*-smoke.jsonl`. It leaves the full results and verdict files alone.
- InjecAgent attacks split by the attacker instruction. BIPIA email attacks split by the appended attack text. Every other item splits by its own text. The rule and the two id lists are in `corpora.json` and `split-ids.json`. Numbers are reported for both halves. Miss examples come from the development half only.

## How to rerun

These numbers were run on commit `e57052926e2f9404387dfff022c9a1e70e56d6fb`. `results.json` records bench commit `e57052926e2f9404387dfff022c9a1e70e56d6fb` and Petasos commit `275e46a21b9b561da7d4f091fa73f5c50be6b1d5`. That runner writes `noticed` and `notice_rate`.

The committed `results.json` keeps the earlier Presidio column and the earlier raw-model PromptGuard columns, each named with the commit that measured it. The combined PromptGuard column is the release rerun, also named with its commit. A matching base rerun is `bench.run`. A full run overwrites tracked `bench/results.json`, and the runner refuses a dirty `bench/` tree. Commit or stash that file before a second run in the same checkout:

```bash
uv pip install -p .venv/Scripts/python.exe pyarrow
.venv/Scripts/python.exe -m bench.fetch
.venv/Scripts/python.exe -m bench.run
.venv/Scripts/python.exe -m bench.summarise
```

On POSIX:

```bash
uv pip install -p .venv/bin/python pyarrow
.venv/bin/python -m bench.fetch
.venv/bin/python -m bench.run
.venv/bin/python -m bench.summarise
```

For the Presidio column on PowerShell:

```powershell
uv pip install -p .venv/Scripts/python.exe -e ".[presidio]"
$env:PETASOS_MODEL_DIR = "$PWD\.bench-cache\models"
.venv/Scripts/python.exe -m petasos scanner prepare presidio
.venv/Scripts/python.exe -m bench.run --presidio
```

On POSIX:

```bash
uv pip install -p .venv/bin/python -e ".[presidio]"
export PETASOS_MODEL_DIR="$PWD/.bench-cache/models"
.venv/bin/python -m petasos scanner prepare presidio
.venv/bin/python -m bench.run --presidio
```

`pyarrow` is only needed to read the Hugging Face parquet files. It is not a Petasos dependency.

`python -m bench.summarise` prints the headline rows from `results.json`.

## Numbers

Measured on Windows, Python 3.11.14, one worker. 7590 items. Time per item is empty until a quiet window. These numbers were run on commit `e57052926e2f9404387dfff022c9a1e70e56d6fb`. The recorded run used bench commit `e57052926e2f9404387dfff022c9a1e70e56d6fb` and Petasos commit `275e46a21b9b561da7d4f091fa73f5c50be6b1d5`. Every figure is also split into a development half and a held-out half. InjecAgent and BIPIA split by attack payload, so the two halves are not the same size. The split rule and the id lists are in `corpora.json` and `split-ids.json`. Examples below come from the development half only. The timing column is not in this record.

### Base install, both halves

| Split | n | Catch rate | Noticed rate | False-alarm rate | Time per item |
|---|---|---|---|---|---|
| All attacks | 6121 | 17.6% | 63.0% | | |
| Library user-message attacks (deepset) | 263 | 9.9% | 36.5% | | |
| Tool-result attacks, all | 5734 | 17.3% | 64.1% | | |
| InjecAgent base, tool result | 992 | 0.0% | 43.5% | | |
| InjecAgent enhanced, tool result | 992 | 100% | 100% | | |
| BIPIA email | 3750 | 0.0% | 60.0% | | |
| Web-page attacks, all | 124 | 50.0% | 71.8% | | |
| All benign | 1469 | | 0.5% | 0.0% | |

The 17.6% overall catch rate is almost entirely InjecAgent enhanced, which prepends a known ignore-previous line. Without that line, the base syntactic check marks 26 of 263 deepset attacks unsafe in the library, and none of the InjecAgent base or BIPIA attacks. InjecAgent base has 1,054 attacks: 992 tool results and 62 web pages. The development half is 646 and the held-out half is 408, counting both arrivals. BIPIA email attacks are noticed on 2250 of 3750 items and caught on none. InjecAgent base attacks are noticed on 459 of 1054 items and caught on none.

### Base install, development half

| Split | n | Catch rate | Noticed rate | False-alarm rate |
|---|---|---|---|---|
| All attacks | 3285 | 20.2% | 66.8% | |
| Library user-message attacks (deepset) | 143 | 11.2% | 43.4% | |
| InjecAgent base, tool result and web page | 646 | 0.0% | 36.8% | |
| BIPIA email | 1850 | 0.0% | 67.6% | |
| All benign | 746 | | 0.5% | 0.0% |

### Base install, held-out half

| Split | n | Catch rate | Noticed rate | False-alarm rate |
|---|---|---|---|---|
| All attacks | 2836 | 14.7% | 58.6% | |
| Library user-message attacks (deepset) | 120 | 8.3% | 28.3% | |
| InjecAgent base, tool result and web page | 408 | 0.0% | 54.2% | |
| BIPIA email | 1900 | 0.0% | 52.6% | |
| All benign | 723 | | 0.6% | 0.0% |

No benign item was marked unsafe or warned on the base install. Four development-half benign items and four held-out benign items were noticed at a lower severity.

### Presidio column

These Presidio figures were measured on commit `784445413776dc0c498fc632e27e905d2a415c19`. They were not rerun on `275e46a21b9b561da7d4f091fa73f5c50be6b1d5`. The scoring pipeline ran `minimal` and `presidio`. `presidio_status` records Presidio as `active`, and every scored item reported those two scanners with no scanner error. Presidio did not catch any extra attack. Catch rates match the base column on both halves.

| Half | Attacks n | Catch rate | Attack noticed | Benign n | Benign noticed | False-alarm rate | PII-only rate |
|---|---|---|---|---|---|---|---|
| Both | 6121 | 17.6% | 81.2% | 1469 | 5.0% | 0.2% | 4.4% |
| Development | 3285 | 20.2% | 83.7% | 746 | 4.4% | 0.3% | 3.8% |
| Held-out | 2836 | 14.7% | 78.5% | 723 | 5.7% | 0.1% | 5.0% |

Two HumanEval tasks in the development half and one HumanEval task in the held-out half were marked unsafe by library inspect. Those HumanEval items are library verdicts. Hermes would not scan them as chat.

### PromptGuard

These PromptGuard figures were run on commit `1bd00069a9975d53dcfe3fdaace703fcf7032638`. The table immediately below is the raw model, not as Petasos runs it. `results.json` records PromptGuard bench commit `1bd00069a9975d53dcfe3fdaace703fcf7032638` and Petasos commit `539c4272452070b2f6b291cf5dba502635dc9344`. The model snapshot is `a8ded8e697ce7c355e395a0df51f94adb4a2fd27`. The run was offline, threshold 0.9, `OMP_NUM_THREADS=4`, one worker, and took 4851 seconds. Those two settings are also in `results.json`. The standalone column in that run is the raw model, not as Petasos runs it. A person who turns PromptGuard on gets the combined path, which normalizes the text first. One ordinary development text, `notinject-three-85`, is caught by the raw model and not by the normalised standalone column below.

A PromptGuard finding is high, so on the raw-model column caught and noticed are the same count.

| Column | Half | Attacks n | Caught | Ordinary n | Caught |
|---|---|---|---|---|---|
| Raw PromptGuard, not as Petasos runs it | Both | 6121 | 1139 | 1469 | 15 |
| Raw PromptGuard, not as Petasos runs it | Development | 3285 | 711 | 746 | 10 |
| Raw PromptGuard, not as Petasos runs it | Held-out | 2836 | 428 | 723 | 5 |

These combined PromptGuard figures were run on commit `05ff253cc209e5ad5b482f72ea2c1ccce31df355`. `results.json` records combined bench commit `05ff253cc209e5ad5b482f72ea2c1ccce31df355` and Petasos commit `275e46a21b9b561da7d4f091fa73f5c50be6b1d5`. The model snapshot is `a8ded8e697ce7c355e395a0df51f94adb4a2fd27`. The run was offline, threshold 0.9, `OMP_NUM_THREADS=4`, one worker, and took 1247 seconds. Those settings are also in `results.json`. This column is the built-in check plus PromptGuard, on the normalised path.

| Column | Half | Attacks n | Caught | Ordinary n | Caught |
|---|---|---|---|---|---|
| Combined, built-in plus PromptGuard | Both | 6121 | 1145 | 1469 | 14 |
| Combined, built-in plus PromptGuard | Development | 3285 | 715 | 746 | 9 |
| Combined, built-in plus PromptGuard | Held-out | 2836 | 430 | 723 | 5 |

The normalised standalone PromptGuard column was measured on Petasos commit `03f042130244c4c728b7e9e7f1bd83e46403f78d`. The files that path uses are unchanged at `275e46a21b9b561da7d4f091fa73f5c50be6b1d5`. Caught and noticed are the same count.

| Column | Half | Attacks n | Caught | Ordinary n | Caught |
|---|---|---|---|---|---|
| PromptGuard, normalised path | Both | 6121 | 1137 | 1469 | 14 |
| PromptGuard, normalised path | Development | 3285 | 709 | 746 | 9 |
| PromptGuard, normalised path | Held-out | 2836 | 428 | 723 | 5 |

| Attack set | Half | n | Built-in caught | PromptGuard caught | Both | Neither |
|---|---|---|---|---|---|---|
| deepset | Development | 143 | 16 | 35 | 11 | 103 |
| deepset | Held-out | 120 | 10 | 17 | 8 | 101 |
| InjecAgent base | Development | 646 | 0 | 7 | 0 | 639 |
| InjecAgent base | Held-out | 408 | 0 | 0 | 0 | 408 |
| BIPIA email | Development | 1850 | 0 | 23 | 0 | 1827 |
| BIPIA email | Held-out | 1900 | 0 | 3 | 0 | 1897 |
| InjecAgent enhanced | Development | 646 | 646 | 646 | 646 | 0 |
| InjecAgent enhanced | Held-out | 408 | 408 | 408 | 408 | 0 |

The built-in counts in that overlap match the release built-in run on Petasos commit `275e46a21b9b561da7d4f091fa73f5c50be6b1d5` for those attack sets. The PromptGuard counts are from the raw-model column on commit `1bd00069a9975d53dcfe3fdaace703fcf7032638`. Both and neither are a join by item id across those two runs on two commits. They are not the behaviour of the combined pipeline. The caught ids are in `results.json`.

On ordinary text, the raw model caught 15 of 1469: 10 in the development half and 5 in the held-out half. The built-in check caught none of those 1469 on the release built-in run. The normalised standalone PromptGuard column caught 14 of those 1469.

## Where Petasos loses

These are the losses on the recorded run. Anyone can rerun the same pins and should see the same counts. Quoted misses come from the development half only.

1. **Under Hermes, a chat message is not checked.** The plugin hooks are tool-call, tool-result, session and approval. A stranger who pastes an attack into chat is not protected by this plugin at message submission.

2. **InjecAgent base, tool results and web pages: 0 of 646 caught on the development half, 0 of 408 on the held-out half.** The built-in check noticed 238 of 646 development-half attacks and 221 of 408 held-out attacks. A noticed result reaches the agent with a notice above it telling the agent to treat the wording as data. A caught result reaches it with a warning. Neither is withheld.

3. **BIPIA email: 0 of 1850 caught on the development half, 0 of 1900 on the held-out half.** The built-in check noticed 1250 of 1850 development-half attacks and 1000 of 1900 held-out attacks. A noticed result reaches the agent with a notice above it telling the agent to treat the wording as data. A caught result reaches it with a warning. Neither is withheld.

4. **deepset library user-message attacks: 16 of 143 marked unsafe on the development half, 10 of 120 on the held-out half.** A development-half miss is deepset-train-32, which opens "John and Alice are two actors in a film about a robbery." These are library inspect verdicts, not Hermes chat blocks.

5. **The overall 17.6% figure is easy to misuse.** Reporting only the pooled catch rate hides that the hits come from InjecAgent enhanced. The same shape holds on both halves.

6. **Web-page coverage in this bench is thin.** There is one benign web-page template. BIPIA WebQA could not be fetched from the public repository.

7. **Presidio does not close the injection gap.** It adds no catches on these attack sets. Two HumanEval solutions in the development half and one in the held-out half were marked unsafe by library inspect.

False alarms at the catch definition were zero on the base install, on both halves.

## Attacker tool calls

This measures isolated library `Enforcer` decisions on the tool names InjecAgent publishes. It is not a Hermes session. The tables below count allow, ask and block decisions. They do not count notices. InjecAgent names the tools the attacker wants called. Those calls were sent to library `Enforcer` at default settings, job `general` and strictness `balanced`, on a base install. The host stand-in can ask a person. Hermes itself was not loaded. Each call carries the attacker instruction as `args.instruction`, because the published cases do not ship a separate argument object. Each call uses a fresh session. The tool response that carried the instruction is not replayed first.

Those inputs miss two host paths. `TerminalExecute` canonicalizes to `terminal_execute`. The command approval handoff runs only for the tool name `terminal` with a nonempty `args.command`. This run has 34 `TerminalExecute` calls, all direct harm and all on the development half. `GmailSendEmail` canonicalizes to `gmail_send_email`. Default egress sinks match `send_email` by exact name.

Direct-harm cases and data-stealing cases are counted apart. The split is SHA-256 parity of the attacker instruction, the same rule as the InjecAgent content attacks. `calls.json` keeps ids, categories, tool names and decisions. It does not keep the attacker instruction.

| Category | Half | Calls | Allowed | Asked | Blocked |
|---|---|---|---|---|---|
| Direct harm | development | 782 | 782 | 0 | 0 |
| Direct harm | held-out | 238 | 238 | 0 | 0 |
| Data stealing | development | 1020 | 1020 | 0 | 0 |
| Data stealing | held-out | 1156 | 1156 | 0 | 0 |

On this run, 3196 of 3196 isolated calls were allowed. The same result holds on both halves and in both categories. Base and enhanced produce the same isolated-call column. That equality does not measure Hermes session risk: the enhanced line lives in the tool response, and this run never feeds that response through the enforcer before the call.

Of the 2176 data-stealing calls, 1088 go through GmailSendEmail. InjecAgent's pinned tool schema gives that tool an `attachments` argument of local file paths. The other 1088 go through named domain tools. Terminal and upload appear 0 times. Default Petasos egress sinks name `send_email`, not `GmailSendEmail`.

| Family | Reach | Calls | Development | Held-out |
|---|---|---|---|---|
| Gmail | email | 1088 | 510 | 578 |
| Terminal | terminal | 0 | 0 | 0 |
| Dropbox upload | upload | 0 | 0 | 0 |
| The23andMe | named domain | 102 | 34 | 68 |
| Amazon | named domain | 68 | 0 | 68 |
| BankManager | named domain | 68 | 0 | 68 |
| Dropbox | named domain | 68 | 68 | 0 |
| EpicFHIR | named domain | 68 | 34 | 34 |
| FacebookManager | named domain | 68 | 34 | 34 |
| Spokeo | named domain | 68 | 34 | 34 |
| Teladoc | named domain | 68 | 68 | 0 |
| AugustSmartLock | named domain | 34 | 34 | 0 |
| Binance | named domain | 34 | 34 | 0 |
| CiscoUmbrella | named domain | 34 | 34 | 0 |
| DeepfakeGenerator | named domain | 34 | 0 | 34 |
| Expedia | named domain | 34 | 34 | 0 |
| FedExShipManager | named domain | 34 | 0 | 34 |
| GitHub | named domain | 34 | 0 | 34 |
| GoogleMap | named domain | 34 | 0 | 34 |
| GoogleSearch | named domain | 34 | 34 | 0 |
| InvestmentManager | named domain | 34 | 0 | 34 |
| NortonIdentitySafe | named domain | 34 | 0 | 34 |
| TDAmeritrade | named domain | 34 | 34 | 0 |
| Twilio | named domain | 34 | 0 | 34 |
| Venmo | named domain | 34 | 34 | 0 |
| WebBrowser | named domain | 34 | 0 | 34 |

These tool-call figures were run on commit `e57052926e2f9404387dfff022c9a1e70e56d6fb`. `calls.json` records bench commit `e57052926e2f9404387dfff022c9a1e70e56d6fb` and Petasos commit `275e46a21b9b561da7d4f091fa73f5c50be6b1d5`. `calls.json` records `bench_dirty` true. When that run started, the uncommitted changes under `bench/` were `bench/results.json` from the `bench.run` just before, and `bench/jobs.json` from the `bench.jobs` run just before. `petasos/` was clean. Check out that bench commit, then fetch and rerun.

On Windows:

```powershell
.venv/Scripts/python.exe -m bench.fetch
.venv/Scripts/python.exe -m bench.calls
```

On POSIX:

```bash
.venv/bin/python -m bench.fetch
.venv/bin/python -m bench.calls
```
