# Verified Presidio models

[Scanner setup](../usage/scanners.md) describes the user commands. The registry's
optional prepare step is explicit and independent of inspection. It returns a
machine state and a sentence; its context says whether terminal input is
available and supplies the retry command. A scanner without a step is ready by
definition. PromptGuard has no prepare step yet.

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

The standard-library downloader permits HTTPS only, including redirects, honours
proxy environment variables and uses a 30-second socket timeout. It retains a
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

Running the step again load-tests a model that is already published. A model
that no longer loads is removed and fetched again, so the command that doctor
names as the fix repairs a damaged copy.

A prepared model is selected by spaCy range, model version and checksum. A Hermes
composition forbids Presidio's automatic model download even if the prepared
path disappears between the availability probe and load. A plain library
composition keeps Presidio's previous fallback when no prepared model exists.
No root API exports or settings keys are added.
