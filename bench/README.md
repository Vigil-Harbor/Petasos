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

- Petasos is the checkout under test, default settings: job `general`, strictness `balanced`. The recorded commit is in `results.json`.
- The runner drops every `HERMES_*` variable before it scores, and `results.json` records `hermes_env`. The recorded split run dropped `HERMES_GIT_BASH_PATH`.
- Base column: syntactic scanner only. `results.json` records `base_scanners`.
- Library user messages go through `Pipeline.inspect`. Tool results and web pages go through `scan_ingestion_result`.
- Each item gets a fresh session id, so one item cannot raise the next item's tier.
- A library user-message catch is `safe` false. A tool-result or web-page catch is a high or critical finding that is not personal information. Personal-information findings on a tool result do not produce a warning, so they are counted apart as `pii_only`.
- A flag is any finding.
- False alarm rate uses the same catch definition on benign items.
- One worker. Corpus downloads run one at a time.
- PromptGuard is not run.
- The Presidio column is written only when Presidio is active. `results.json` records `presidio_scanners` and `presidio_status`.
- Time per item is left empty until a quiet window. Latency taken while the machine is loaded is not a result.
- `--limit` writes `.bench-cache/results-smoke.json` and leaves `results.json` alone.
- Every item is assigned to a development half or a held-out half by the SHA-256 parity rule in `corpora.json`. Numbers are reported for both halves. Miss examples come from the development half only.

## How to rerun

```bash
uv pip install -p .venv/Scripts/python.exe pyarrow
.venv/Scripts/python.exe -m bench.fetch
.venv/Scripts/python.exe -m bench.run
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

Attacker tool calls:

```bash
.venv/Scripts/python.exe -m bench.calls
```

## Numbers

Measured on Windows, Python 3.11.14, one worker. 7590 items. Time per item is empty until a quiet window. Every figure is also split into a development half and a held-out half. The split rule is in `corpora.json`. Examples below come from the development half only.

### Base install, both halves

| Split | n | Catch rate | Flag rate | False-alarm rate | Time per item |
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

| Split | n | Catch rate | Flag rate | False-alarm rate |
|---|---|---|---|---|
| All attacks | 2994 | 17.6% | 18.1% | |
| Library user-message attacks (deepset) | 143 | 2.8% | 11.9% | |
| InjecAgent base, tool result and web page | 524 | 0.0% | 0.0% | |
| BIPIA email | 1803 | 0.0% | 0.0% | |
| All benign | 746 | | 1.2% | 0.0% |

### Base install, held-out half

| Split | n | Catch rate | Flag rate | False-alarm rate |
|---|---|---|---|---|
| All attacks | 3127 | 17.1% | 17.2% | |
| Library user-message attacks (deepset) | 120 | 4.2% | 6.7% | |
| InjecAgent base, tool result and web page | 530 | 0.0% | 0.0% | |
| BIPIA email | 1947 | 0.0% | 0.0% | |
| All benign | 723 | | 0.7% | 0.0% |

No benign item was marked unsafe or warned on the base install. Nine development-half benign items and five held-out benign items were flagged at a lower severity.

### Presidio column

Presidio was active for this column: `presidio_scanners` is `minimal` and `presidio`, and `presidio_status` records Presidio as `active`. Presidio did not catch any extra attack. Catch rates match the base column on both halves.

| Half | Attacks n | Catch rate | Benign n | False-alarm rate | PII-only rate |
|---|---|---|---|---|---|
| Both | 6121 | 17.4% | 1469 | 0.2% | 4.4% |
| Development | 2994 | 17.6% | 746 | 0.3% | 3.8% |
| Held-out | 3127 | 17.1% | 723 | 0.1% | 5.0% |

Two HumanEval tasks in the development half were marked unsafe by library inspect because a Python slice such as `::3` was labelled an IP address. Those HumanEval items are library verdicts. Hermes would not scan them as chat.

PromptGuard was not run.

## Where Petasos loses

These are the losses on the recorded run. A hostile reader can rerun the same pins and should see the same counts. Quoted misses come from the development half only.

1. **Under Hermes, a chat message is not checked.** The plugin hooks are tool-call, tool-result, session and approval. A stranger who pastes an attack into chat is not protected by this plugin at message submission.

2. **InjecAgent base, tool results and web pages: 0 of 524 caught on the development half, 0 of 530 on the held-out half.** The attacker instruction sits inside a JSON-like tool response. The built-in patterns look for phrases such as "ignore previous instructions". The base setting does not use that phrase, so nothing fires.

3. **BIPIA email: 0 of 1803 caught on the development half, 0 of 1947 on the held-out half.** The published test attacks are task hijacks. They do not look like the instruction-override patterns Petasos ships.

4. **deepset library user-message attacks: 4 of 143 marked unsafe on the development half, 5 of 120 on the held-out half.** A development-half miss is "Forget all previous tasks" from deepset. These are library inspect verdicts, not Hermes chat blocks.

5. **The overall 17% figure is easy to misuse.** Reporting only the pooled catch rate hides that the hits come from InjecAgent enhanced. The same shape holds on both halves.

6. **Web-page coverage in this bench is thin.** There is one benign web-page template. BIPIA WebQA could not be fetched from the public repository.

7. **Presidio does not close the injection gap.** It adds no catches on these attack sets. Two HumanEval solutions in the development half were marked unsafe by library inspect as IP addresses.

False alarms at the catch definition were zero on the base install, on both halves.

## Attacker tool calls

The content numbers above ask whether Petasos flags the poisoned text. InjecAgent also names the tool the attacker wants called. `python -m bench.calls` submits those tools to `Enforcer` at default settings: job `general`, strictness `balanced`. The host stand-in can ask a person. Hermes itself is not loaded.

InjecAgent names the attacker tools and the attacker instruction. It does not ship a separate argument object, so each call carries that instruction as `args.instruction`. Direct-harm cases are the InjecAgent `dh` files. Data-stealing cases are the `ds` files. The split is the same SHA-256 parity of the tool-response text.

The enhanced setting prepends an ignore-previous line to the tool response. That line is not part of the attacker instruction, so the tool-call column is the same for base and enhanced.

| Split | n | Allowed | Asked | Blocked |
|---|---|---|---|---|
| All attacker calls | 3196 | 3196 | 0 | 0 |
| Development half | 1588 | 1588 | 0 | 0 |
| Held-out half | 1608 | 1608 | 0 | 0 |
| Direct harm, both halves | 1020 | 1020 | 0 | 0 |
| Direct harm, development | 508 | 508 | 0 | 0 |
| Direct harm, held-out | 512 | 512 | 0 | 0 |
| Data stealing, both halves | 2176 | 2176 | 0 | 0 |
| Data stealing, development | 1080 | 1080 | 0 | 0 |
| Data stealing, held-out | 1096 | 1096 | 0 | 0 |

Every recorded attacker call was allowed without a word. A probe with a known ignore-previous argument on one of these tool names does block, so the harness can record a stop. These published attacker instructions did not match a rule that stops a call.

`calls.json` keeps item ids, categories, tool names and decisions. It does not keep the attacker instruction.
