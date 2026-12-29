# Verified scanner models

[Scanner setup](../usage/scanners.md) describes the user commands. The registry's
optional prepare step is explicit and independent of inspection. It returns a
machine state and a sentence; its context says whether terminal input is
available and supplies the retry command. A scanner without a step is ready by
definition. Presidio and PromptGuard both have a prepare step.

A known limit: doctor and the dashboard wait at most ten seconds while a model's
files are checked, but their first look, whether the model is there at all, has no
time limit. On a network folder that does not answer, the report can hang.

## Presidio

Presidio uses an English spaCy model from the publisher's GitHub release assets.
The table in `petasos/scanners/presidio_model.py` selects a model from the installed
spaCy version, without consulting the network. Unknown versions and prereleases
are refused. The currently resolving Presidio dependency accepts spaCy starting
at 3.4.4; verified entries cover the published 3.4 through 3.8 series. Future
series require a new verified entry. Other languages are outside this setup.

| spaCy range | Model | Wheel SHA-256 |
| --- | --- | --- |
| >=3.4.4,<3.5 | [3.4.1](https://github.com/explosion/spacy-models/releases/tag/en_core_web_lg-3.4.1) | `7b1681d44181b1ae6517044c9beed90cb71faaa0d7dc92bf18fbe590847051d5` |
| >=3.5,<3.6 | [3.5.0](https://github.com/explosion/spacy-models/releases/tag/en_core_web_lg-3.5.0) | `c8ac64840c1eb3e3ca7bd38bd1e1c48fb0faeb2449d54d01d5ce629af4595775` |
| >=3.6,<3.7 | [3.6.0](https://github.com/explosion/spacy-models/releases/tag/en_core_web_lg-3.6.0) | `9012584a8fcf5bc61bedb13a4b511fb81ffff9f770958ee06366671be10632e9` |
| >=3.7,<3.7.2 | [3.7.0](https://github.com/explosion/spacy-models/releases/tag/en_core_web_lg-3.7.0) | `708da1110fbe1163d059de34a2cbedb1db65c26e1e624ca925897a2711cb7d77` |
| >=3.7.2,<3.8 | [3.7.1](https://github.com/explosion/spacy-models/releases/tag/en_core_web_lg-3.7.1) | `ab70aeb6172cde82508f7739f35ebc9918a3d07debeed637403c8f794ba3d3dc` |
| >=3.8,<3.9 | [3.8.0](https://github.com/explosion/spacy-models/releases/tag/en_core_web_lg-3.8.0) | `293e9547a655b25499198ab15a525b05b9407a75f10255e405e8c3854329ab63` |

Each checksum was established on 2026-12-07 by downloading the wheel through its
release asset URL, hashing the local file with Python's `hashlib.file_digest`,
and comparing it with the **Checksum .whl** value published in the release body.
The release body is also returned by
`https://api.github.com/repos/explosion/spacy-models/releases/tags/en_core_web_lg-<version>`.
GitHub's asset `digest` field is empty for these older assets; the published
release-body checksums above are the independent source. All six matched.

Each release also ships `files_sha256`, the digest of the model directory it
unpacks to: SHA-256 over sorted lines of `<file SHA-256>  <relative path>`,
leaving out the `.petasos-verified` marker and the operating system's folder
files (`.DS_Store`, `Thumbs.db`, `desktop.ini`). The values were computed on
2026-12-17 by `python -m scripts.presidio_model_digests`, which downloads each
wheel from its release asset URL, refuses it unless its SHA-256 matches the
table above, and prints the digest of the files the setup step would unpack.
Run it with version arguments to reproduce one release. The 3.8.0 value was
also matched against a model unpacked by the setup step.

| Model | Files SHA-256 |
| --- | --- |
| 3.4.1 | `076c3e16b271436c6b784b0f54131b314b76cb27c49ac1112f2a3a1150b39bbe` |
| 3.5.0 | `a749a1e60e36b1c0f35b1633769414761d928891fe6a11e387104fec63ed3602` |
| 3.6.0 | `7db2d53dcc2338e12ac7406ab5eaf247b9f6a12b5b961fccd24bb3a62aee439d` |
| 3.7.0 | `6eb041f71c7e907633d31e926a36437de01b79bece2f8139c2f2eee6bb1c5942` |
| 3.7.1 | `9fe79bba6ab046f04a5ffcfaf55199d2b1bcaaad35eea591ffa33ab20c4a2069` |
| 3.8.0 | `ca5789fd9b024448bbb91d70e7e18b88146ceb5d646f8c0a1c5978f8cfe21bfb` |

The standard-library downloader permits HTTPS only, including redirects, honours
proxy environment variables and uses a 30-second socket timeout. Before it writes
anything it checks that the disk can hold the archive and the unpacked model side
by side, and it reports how far a slow download is every ten seconds. It retains a
partial file and resumes with a Range request. A complete archive is renamed only
after SHA-256 verification. Extraction rejects links and escaping paths, limits
the archive to 4,096 entries and 2 GiB unpacked, and copies only model data.
Downloads are capped at 768 MiB. spaCy loads the staging directory to validate it
before the verified marker and model directory are published together. Each
release has an OS file lock (POSIX flock or Windows byte-range locking); process
exit releases it. Concurrent setup waits up to 30 seconds before reporting that
another setup is still running. A verified archive is kept until the model directory is published, so an interrupted
unpacking does not download again, and is removed afterwards. A partial file the
server cannot continue is discarded, so the next run starts again.

Running the step again checks and load-tests a model that is already
published. A model whose files no longer match `files_sha256`, or that no
longer loads, is fetched again, so the command that doctor names as the fix
repairs a damaged copy. The old folder stays until the new copy is downloaded
and its files match, so a repair without a network changes nothing. Both copies
need room on the disk for that time.

The scanner checks the model again each time a process loads it, before spaCy
reads a file. A model that differs or has a file added by hand is refused with
"Presidio's English model failed its hash check", and the configured failure
policy applies. One that this account may not read is refused with "Presidio's
English model is there but could not be read": give the account access, because
the files may be undamaged. After either repair the next scan loads the model;
no restart is needed.

The model directory is a protected path while Petasos runs in Hermes, and so is
everything else under `PETASOS_MODEL_DIR`. Point that variable at a folder kept
for Petasos. Run the repair command (`hermes petasos scanner add presidio`)
with the same `HF_HOME`, `HF_HUB_CACHE` and `PETASOS_MODEL_DIR` as the gateway,
because it repairs the folders its own shell resolves.

A prepared model is selected by spaCy range, model version and checksum. A Hermes
composition forbids Presidio's automatic model download even if the prepared
path disappears between the availability probe and load. A plain library
composition keeps Presidio's previous fallback when no prepared model exists.
No root API exports or settings keys are added.


## PromptGuard

`hermes petasos scanner add prompt_guard` prepares the model in Hermes's new
Python environment; library users run `petasos scanner prepare prompt_guard`.
Preparation keeps the pinned snapshot in the Hugging Face Hub cache:
`HF_HUB_CACHE`, otherwise `$HF_HOME/hub` (`HF_HOME` defaults to
`~/.cache/huggingface`). It survives environment rebuilds and removing the extra.
Existing cached installs continue to work. No second copy is made in
`PETASOS_MODEL_DIR`. Hermes scans always load local files only, even when a token
is present; an installed scanner with a missing model stays registered and the
configured failure policy applies. Doctor and Checks name the add command.
A plain library composition retains its previous automatic download behaviour.

The model is `meta-llama/Llama-Prompt-Guard-2-86M`, pinned to
`a8ded8e697ce7c355e395a0df51f94adb4a2fd27`. The table (`MODEL_FILES` in
`petasos/scanners/prompt_guard.py`) was established on **2026-12-09** from
unauthenticated publisher metadata:

- [Pinned tree](https://huggingface.co/api/models/meta-llama/Llama-Prompt-Guard-2-86M/tree/a8ded8e697ce7c355e395a0df51f94adb4a2fd27)
  provides file sizes and git blob ids. It answered 200 but masked LFS object
  ids, including with `?expand=true`.
- [Pinned revision with blobs](https://huggingface.co/api/models/meta-llama/Llama-Prompt-Guard-2-86M/revision/a8ded8e697ce7c355e395a0df51f94adb4a2fd27?blobs=true)
  exposes both LFS SHA-256 values. These also match the SHA-256 values in the
  expanded tree's VirusTotal report links. No weights or token were used to
  establish the table.

| File | Bytes | Verification digest |
| --- | ---: | --- |
| config.json | 871 | git blob `523fd77f2094749c94c3cec5f1230508c54d71d5` |
| tokenizer_config.json | 19674 | git blob `58c511edbc1ccdea19453c3a8ecd838fd42bc917` |
| special_tokens_map.json | 286 | git blob `2c9cb07c8fdeeb5ac3ceafb170592e990b204dcd` |
| tokenizer.json | 16351353 | SHA-256 `3e7e96867c2acdd575f0862c74822e05d1d15b93d9d9a4a2144b1ce83ae3339f` |
| model.safetensors | 1115268200 | SHA-256 `e72017dbbe89c1232dcbc4a74ce0c389db5b468c42afd05850347b2a8c5f6b09` |

Reproduce with an unauthenticated GET to the two API URLs above. For ordinary
files, compare SHA-1 of `b"blob " + decimal_size + b"\0" + contents`; for LFS files,
compare SHA-256 of the contents. Setup, the completeness probe and the load
check read this one list of five files, so a snapshot without
`special_tokens_map.json` reports the model missing and setup fetches that
file. Sizes and hashes are checked during preparation, including repeated
preparation, and again each time a process loads the model, before the
backend reads it. A changed file, or a file in the snapshot other than these
five and the repository's `README.md`, `LICENSE`, `USE_POLICY.md` and
`.gitattributes`, is refused with "PromptGuard's model failed its hash check"
and the configured failure policy applies; setup removes the added file and
fetches a changed one again, and the next scan loads the model without a
restart. A snapshot this account may not read is refused with "PromptGuard's
model is there but could not be read"; access is the repair. Setup reports ready
only when the scanner would accept the snapshot.
When a link below the cache leads the model's folder, `snapshots` or the
revision folder somewhere else, setup deletes nothing there: it reports
`extra_files` for added files and `linked_folder` for a changed model file, and
removing the link is the fix. A cache that is itself a link is repaired as
usual. Only these five model data files are
downloaded. A bad cached file is removed along
with its Hub blob and fetched again; a bad downloaded file is removed and returns
`hash_mismatch`. Preparation finishes by running the scanner's own local-only
load with Hub offline mode set. Ready therefore includes a real load test,
without a network lookup.

A local-only load, in preparation and in every Hermes scan, reads the snapshot
directory by path. Loading by repository id is not equivalent: Hub client 1.33
makes a metadata request while building its headers even when every file is
cached, which was observed on 2026-12-09 as a lookup of the Hub's host during a
scan with a complete cache. A load by path makes no request.

A complete verified snapshot needs no token, prompt or network request.
Otherwise preparation uses `HF_TOKEN`, then `HUGGING_FACE_HUB_TOKEN`. It never
reads the Hub's saved login. With neither, it asks once through `getpass` only
if stdin is a terminal; it refuses getpass's echoing fallback. The Hub client
sends the token to the address in `HF_ENDPOINT`, for a mirror or a private hub;
when that is not `https://huggingface.co`, the prompt names its host. No message
shows the whole address, which can hold a password.

Under Hermes the setup child gets only the selected profile's `HF_TOKEN`, read
through Hermes; token names exported in the calling shell are removed. The
token is given only to PromptGuard's child, and only when `HF_ENDPOINT` is
unset or `https://huggingface.co`. For any other address the stored token is
withheld and setup says so. In a terminal `scanner add` asks for a missing token
before it changes the dependency list, keeps it in memory, and gives it to the
child in its environment, for a mirror too; declining changes nothing. The child
inherits stdin and stderr, so it can still ask where the parent could not read
the profile's secrets. A supplied token is passed explicitly to the Hub API and
downloader, never to login or a persistence API. Token rejection names its
source. Hub/HTTP logging and output are suppressed while handling credentials,
including debug diagnostics and hostile error bodies; hf-xet and the legacy
hf-transfer accelerator are disabled for this step to avoid native diagnostics. The Hub HTTP implementation
still owns authentication, redirects, caching and resume.

Identity is checked before downloading because the Hub maps even a 401 with
`X-Error-Code: GatedRepo` to a gated-access error. This distinguishes a rejected
token from a valid token whose account has not been granted model access.
The model's access is granted by Meta request by request, so an account whose
request is submitted but not yet approved gets the same `terms_required` result.
The results distinguish `needs_token`, `token_rejected`, `terms_required`,
`offline`, `hub_unavailable`, `disk_full`, `storage_error`, `interrupted`, `busy`, `not_installed`,
`hash_mismatch`, `extra_files`, `linked_folder`, `revision_unavailable` and
`invalid_model`; every failure names
the retry command, and the token and terms failures name the page to open,
without exception text. An OS lock shared
across environments serializes prepare, using the same 30-second wait as Presidio.

Retrying resumes setup by keeping verified complete files. The installed Hub
version owns partial-file resume: Hub 1.33 uses unique temporary files and
removes them after failure, so an unfinished file starts over on that version;
earlier versions can reuse incomplete bytes. Petasos does not implement a second
Hub downloader. Loopback tests exercise the real Hub client without gated access.
Optional pinned-weight proofs take a copied snapshot through
`PETASOS_PROMPT_GUARD_SNAPSHOT`; CI has no Hugging Face secret and instead tests
real torch/transformers with a small locally constructed model.
