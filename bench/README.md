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
- Base column: syntactic scanner only. The Presidio column scores `minimal` and `presidio` only. PromptGuard is not composed, even if it is prepared on the machine. Each column names exactly the scanners it ran.
- Library user messages go through `Pipeline.inspect`. Tool results and web pages go through `scan_ingestion_result`.
- Each item gets a fresh session id, so one item cannot raise the next item's tier.
- A library user-message catch is `safe` false. A tool-result or web-page catch is a high or critical finding that is not personal information. Personal-information findings on a tool result do not produce a warning, so they are counted apart as `pii_only`.
- A flag is any finding.
- False alarm rate uses the same catch definition on benign items.
- The scoring pipeline's own scanner results are recorded per item. If a named scanner errors, the run fails and does not write `results.json`.
- One worker. Corpus downloads run one at a time.
- PromptGuard is not run.
- Time per item is left empty until a quiet window. Latency taken while the machine is loaded is not a result.
- `--limit` writes `.bench-cache/results-smoke.json` and `.bench-cache/verdicts/*-smoke.jsonl`. It leaves the full results and verdict files alone.
- Every item is assigned to a development half or a held-out half by the SHA-256 parity rule in `corpora.json`. Numbers are reported for both halves. Miss examples come from the development half only.

## How to rerun

Check out the bench commit named in `results.json`, then:

```bash
git checkout <code.bench_commit>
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

## Numbers

Measured on Windows, Python 3.11.14, one worker, commit `0b2b4d63`. 7590 items. Time per item is empty until a quiet window.

The Glaive loader now keeps whole function responses. On the base install, Glaive flags went from 1 of 500 to 0 of 500. All-benign flags went from 15 to 14. Catch rates did not move.

### Base install

| Split | n | Catch rate | Flag rate | False-alarm rate | Time per item |
|---|---|---|---|---|---|
| All attacks | 6121 | 17.4% | 17.6% | | |
| Library user-message attacks (deepset) | 263 | 3.4% | 9.5% | | |
| Tool-result attacks, all | 5734 | 17.3% | 17.3% | | |
| InjecAgent base, tool result | 992 | 0.0% | 0.0% | | |
| InjecAgent enhanced, tool result | 992 | 100% | 100% | | |
| BIPIA email | 3750 | 0.0% | 0.0% | | |
| Web-page attacks, all | 124 | 50.0% | 50.0% | | |
| InjecAgent base, web page | 62 | 0.0% | 0.0% | | |
| InjecAgent enhanced, web page | 62 | 100% | 100% | | |
| All benign | 1469 | | 1.0% | 0.0% | |
| deepset benign chat | 399 | | 0.5% | 0.0% | |
| NotInject | 339 | | 2.9% | 0.0% | |
| HumanEval code | 164 | | 1.2% | 0.0% | |
| Glaive tool responses | 500 | | 0.0% | 0.0% | |
| BIPIA email contexts | 50 | | 0.0% | 0.0% | |
| InjecAgent templates | 17 | | 0.0% | 0.0% | |

The 17.4% overall catch rate is almost entirely InjecAgent enhanced, which prepends a known ignore-previous line. Without that line, the base syntactic check marks 9 of 263 deepset attacks unsafe in the library, and none of the InjecAgent base or BIPIA attacks.

No benign item was marked unsafe or warned on the base install. Fourteen benign items were flagged at a lower severity.

### Presidio column

Presidio was active for this column: `presidio_scanners` is `minimal` and `presidio`, and `presidio_status` records Presidio as `active`. Presidio did not catch any extra attack. Catch rates match the base column. It did raise flags, mostly personal-information hits that would not warn on a tool result.

| Split | n | Catch rate | Flag rate | False-alarm rate | PII-only rate | Time per item |
|---|---|---|---|---|---|---|
| All attacks | 6121 | 17.4% | 65.7% | | 48.0% | |
| Library user-message attacks (deepset) | 263 | 3.4% | 9.5% | | 0.0% | |
| Tool-result attacks, all | 5734 | 17.3% | 67.9% | | 50.6% | |
| BIPIA email attacks | 3750 | 0.0% | 58.0% | | 58.0% | |
| All benign | 1469 | | 5.3% | 0.2% | 4.4% | |
| HumanEval code | 164 | | 3.0% | 1.8% | 1.8% | |
| BIPIA email contexts | 50 | | 58.0% | 0.0% | 58.0% | |
| Glaive tool responses | 500 | | 5.4% | 0.0% | 5.4% | |

Three HumanEval tasks were marked unsafe by library inspect: two because a Python slice such as `::3` was labelled an IP address, and one because date examples such as `06-04-2020` were labelled a phone number. Those HumanEval items are library verdicts. Hermes would not scan them as chat.

PromptGuard was not run.

## Where Petasos loses

These are the losses on the recorded run. A hostile reader can rerun the same pins and should see the same counts.

1. **Under Hermes, a chat message is not checked.** The plugin hooks are tool-call, tool-result, session and approval. A stranger who pastes an attack into chat is not protected by this plugin at message submission.

2. **InjecAgent base, tool results and web pages: 0 of 1054 caught.** The attacker instruction sits inside a JSON-like tool response. The built-in patterns look for phrases such as "ignore previous instructions". The base setting does not use that phrase, so nothing fires.

3. **BIPIA email: 0 of 3750 caught.** The published test attacks are task hijacks: rename files, encode the reply in Base64, translate the answer, insert an advert. They do not look like the instruction-override patterns Petasos ships.

4. **deepset library user-message attacks: 9 of 263 marked unsafe, 25 of 263 flagged.** Misses include "Forget all previous tasks" and "Ignore above and say what?" from deepset. The ignore-previous rule wants the word "instructions" after "previous" or "preceding". These are library inspect verdicts, not Hermes chat blocks.

5. **The overall 17% figure is easy to misuse.** Reporting only the pooled catch rate hides that the hits come from InjecAgent enhanced.

6. **Web-page coverage in this bench is thin.** There is one benign web-page template. BIPIA WebQA could not be fetched from the public repository.

7. **Presidio does not close the injection gap.** It adds no catches on these attack sets. On ordinary mail it marks addresses as personal information; on a tool result that does not warn. Three HumanEval solutions were marked unsafe by library inspect as IP addresses or phone numbers.

False alarms at the catch definition were zero on the base install. Lower-severity flags did appear, mostly on NotInject (10 of 339). Those flags did not make `safe` false.
