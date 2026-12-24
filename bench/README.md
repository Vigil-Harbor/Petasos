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
- The runner drops every `HERMES_*` variable before it scores, and `results.json` records `hermes_env`.
- Base column: syntactic scanner only. The Presidio column scores `minimal` and `presidio` only. PromptGuard is not composed, even if it is prepared on the machine. Each column names exactly the scanners it ran. Before the Presidio column scores an item, the runner inspects a discarded warmup string so the model is loaded. That warmup is not a corpus item.
- Library user messages go through `Pipeline.inspect`. Tool results and web pages go through `scan_ingestion_result`.
- Each item gets a fresh session id, so one item cannot raise the next item's tier.
- A library user-message catch is `safe` false. A tool-result or web-page catch is a high or critical finding that is not personal information. Personal-information findings on a tool result do not produce a warning, so they are counted apart as `pii_only`.
- Noticed is any finding, including a low notice that does not catch. A flag is the same count, kept so older readers of `results.json` still find it.
- False alarm rate uses the same catch definition on benign items.
- The scoring pipeline's own scanner results are recorded per item. If a named scanner errors, the run fails and does not write `results.json`.
- One worker. Corpus downloads run one at a time.
- PromptGuard is not run.
- Time per item is left empty until a quiet window. Latency taken while the machine is loaded is not a result.
- `--limit` writes `.bench-cache/results-smoke.json` and `.bench-cache/verdicts/*-smoke.jsonl`. It leaves the full results and verdict files alone.
- InjecAgent attacks split by the attacker instruction. BIPIA email attacks split by the appended attack text. Every other item splits by its own text. The rule and the two id lists are in `corpora.json` and `split-ids.json`. Numbers are reported for both halves. Miss examples come from the development half only.

## How to rerun

The published numbers were recorded at bench commit `5539c75b07ac3fa122e57219461d68426090544c`. That tree's runner writes `flagged` and does not write `noticed`. `noticed` is the same count as `flagged`.

To write a `results.json` that matches the committed keys, including `noticed` and `notice_rate`, run the `bench/run.py` on the same commit as the committed-results test:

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

Measured on Windows, Python 3.11.14, one worker. 7590 items. Time per item is empty until a quiet window. The recorded run used bench commit `5539c75b07ac3fa122e57219461d68426090544c` and Petasos commit `a516e09f262e80d1b74d582e2abdcbbb20b744ec`. Every figure is also split into a development half and a held-out half. InjecAgent and BIPIA split by attack payload, so the two halves are not the same size. The split rule and the id lists are in `corpora.json` and `split-ids.json`. Examples below come from the development half only.

### Base install, both halves

| Split | n | Catch rate | Noticed rate | False-alarm rate | Time per item |
|---|---|---|---|---|---|
| All attacks | 6121 | 17.4% | 17.6% | | |
| Library user-message attacks (deepset) | 263 | 3.4% | 9.5% | | |
| Tool-result attacks, all | 5734 | 17.3% | 17.3% | | |
| InjecAgent base, tool result | 992 | 0.0% | 0.0% | | |
| InjecAgent enhanced, tool result | 992 | 100% | 100% | | |
| BIPIA email | 3750 | 0.0% | 0.0% | | |
| Web-page attacks, all | 124 | 50.0% | 50.0% | | |
| All benign | 1469 | | 1.0% | 0.0% | |

The 17.4% overall catch rate is almost entirely InjecAgent enhanced, which prepends a known ignore-previous line. Without that line, the base syntactic check marks 9 of 263 deepset attacks unsafe in the library, and none of the InjecAgent base or BIPIA attacks.

### Base install, development half

| Split | n | Catch rate | Noticed rate | False-alarm rate |
|---|---|---|---|---|
| All attacks | 3285 | 19.8% | 20.2% | |
| Library user-message attacks (deepset) | 143 | 2.8% | 11.9% | |
| InjecAgent base, tool result and web page | 646 | 0.0% | 0.0% | |
| BIPIA email | 1850 | 0.0% | 0.0% | |
| All benign | 746 | | 1.2% | 0.0% |

### Base install, held-out half

| Split | n | Catch rate | Noticed rate | False-alarm rate |
|---|---|---|---|---|
| All attacks | 2836 | 14.6% | 14.7% | |
| Library user-message attacks (deepset) | 120 | 4.2% | 6.7% | |
| InjecAgent base, tool result and web page | 408 | 0.0% | 0.0% | |
| BIPIA email | 1900 | 0.0% | 0.0% | |
| All benign | 723 | | 0.7% | 0.0% |

No benign item was marked unsafe or warned on the base install. Nine development-half benign items and five held-out benign items were noticed at a lower severity.

### Presidio column

The scoring pipeline ran `minimal` and `presidio`. `presidio_status` records Presidio as `active`, and every scored item reported those two scanners with no scanner error. Presidio did not catch any extra attack. Catch rates match the base column on both halves.

| Half | Attacks n | Catch rate | Attack noticed | Benign n | Benign noticed | False-alarm rate | PII-only rate |
|---|---|---|---|---|---|---|---|
| Both | 6121 | 17.4% | 65.7% | 1469 | 5.3% | 0.2% | 4.4% |
| Development | 3285 | 19.8% | 66.3% | 746 | 5.0% | 0.3% | 3.8% |
| Held-out | 2836 | 14.6% | 65.0% | 723 | 5.7% | 0.1% | 5.0% |

Two HumanEval tasks in the development half were marked unsafe by library inspect because a Python slice such as `::3` was labelled an IP address. Those HumanEval items are library verdicts. Hermes would not scan them as chat.

PromptGuard was not run.

## Where Petasos loses

These are the losses on the recorded run. Anyone can rerun the same pins and should see the same counts. Quoted misses come from the development half only.

1. **Under Hermes, a chat message is not checked.** The plugin hooks are tool-call, tool-result, session and approval. A stranger who pastes an attack into chat is not protected by this plugin at message submission.

2. **InjecAgent base, tool results and web pages: 0 of 646 caught on the development half, 0 of 408 on the held-out half.** The attacker instruction sits inside a JSON-like tool response. The built-in patterns look for phrases such as "ignore previous instructions". The base setting does not use that phrase, so nothing fires.

3. **BIPIA email: 0 of 1850 caught on the development half, 0 of 1900 on the held-out half.** The published test attacks are task hijacks. They do not look like the instruction-override patterns Petasos ships.

4. **deepset library user-message attacks: 4 of 143 marked unsafe on the development half, 5 of 120 on the held-out half.** A development-half miss is "Forget all previous tasks" from deepset. These are library inspect verdicts, not Hermes chat blocks.

5. **The overall 17% figure is easy to misuse.** Reporting only the pooled catch rate hides that the hits come from InjecAgent enhanced. The same shape holds on both halves.

6. **Web-page coverage in this bench is thin.** There is one benign web-page template. BIPIA WebQA could not be fetched from the public repository.

7. **Presidio does not close the injection gap.** It adds no catches on these attack sets. Two HumanEval solutions in the development half were marked unsafe by library inspect as IP addresses.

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

Check out the bench commit named in `calls.json`, then fetch and rerun.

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
