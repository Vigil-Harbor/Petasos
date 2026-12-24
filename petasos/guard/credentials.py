"""Which files hold a key or a credential, by name, by folder and by where a link leads.

No file is opened to find out: a guard that read a ``.env`` or a saved token
to decide whether it is one would be the leak it looks for.
"""

from __future__ import annotations

import fnmatch
import glob
import os
import re
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

from petasos.guard import disk
from petasos.guard.paths import _native_drive
from petasos.guard.shell_parse import _program

if TYPE_CHECKING:
    from collections.abc import Iterator

    from petasos.guard.bounds import _Work

# How much of a credential a text holds. One value picked out of a settings
# file is what a request header is for; the whole file is not.
_NONE, _PICKED, _VALUES, _KEY = range(4)

KEY_FOLDERS = frozenset({".ssh", ".gnupg"})
KEY_NAMES = frozenset(
    {
        "id_dsa",
        "id_ecdsa",
        "id_ecdsa_sk",
        "id_ed25519",
        "id_ed25519_sk",
        "id_rsa",
    }
)
KEY_SUFFIXES = (".key", ".p12", ".pem", ".pfx", ".ppk")
VALUE_FOLDERS = frozenset({".aws", ".kube", "gcloud"})
VALUE_NAMES = frozenset(
    {
        ".boto",
        ".credentials.json",
        ".env",
        ".envrc",
        ".git-credentials",
        ".netrc",
        ".npmrc",
        ".pgpass",
        ".pypirc",
        ".s3cfg",
        ".vault-token",
        "_netrc",
        "application_default_credentials.json",
    }
)
VALUE_PATHS = (
    ".aws/credentials",
    ".azure/msal_token_cache.json",
    ".cargo/credentials",
    ".cargo/credentials.toml",
    ".codex/auth.json",
    ".composer/auth.json",
    ".config/gh/hosts.yml",
    ".docker/config.json",
    ".gem/credentials",
    ".hermes/auth.json",
    ".kube/config",
    ".terraform.d/credentials.tfrc.json",
    "huggingface/stored_tokens",
    "huggingface/token",
    "/etc/gshadow",
    "/etc/shadow",
)
_ENV_FILE = re.compile(r"\.env\..+|.+\.env")
_ENV_SAMPLE = (".defaults", ".dist", ".example", ".sample", ".schema", ".template")
_KNOWN = KEY_NAMES | VALUE_NAMES | KEY_FOLDERS | VALUE_FOLDERS
_GLOB = re.compile(r"[*?\[]")
_MAX_MATCHES = 10_000
_MAX_LINKS = 64
# The options that take a file and send it, in the shortest form each program accepts.
# The upload rule reads the same table.
_CURL_SENDS = ("-T", "--up")
_WGET_SENDS = ("--body-f", "--post-f")
_SENDS = {
    "curl": _CURL_SENDS,
    "curlie": _CURL_SENDS,
    "wget": _WGET_SENDS,
    "wget2": _WGET_SENDS,
}
# Letters that may stand before ``-T`` in one word (``-sT``). None takes a value or writes.
_CURL_PLAIN = re.compile(r"-[#0-46afgGiIjklLnNqsSvZ]+(?=T)")
# A ``.pem`` whose name says that it is a certificate or a public key.
_PUBLIC_PEM = re.compile(
    r"(?:.*[-_.])?(?:ca|cacert|ca-?(?:bundle|cert|chain)|cert|chain|fullchain"
    r"|pub(?:lic)?(?:[-_]?key)?)\d*\.pem"
)


def _file_kind(path: str) -> int:
    """What the name and folders of ``path`` say the file is."""
    folded = path.casefold().replace("\\", "/")
    parts = [part for part in folded.split("/") if part and part != "."]
    if not parts:
        return _NONE
    name, folders = parts[-1], parts[:-1]
    if name.endswith(".pub") or name.startswith(("authorized_keys", "known_hosts")):
        return _NONE
    if name == "config" and ".ssh" in folders:
        return _NONE
    if name in KEY_NAMES or not KEY_FOLDERS.isdisjoint(parts):
        return _KEY
    if name.endswith(KEY_SUFFIXES):
        return _NONE if _PUBLIC_PEM.fullmatch(name) and "priv" not in name else _KEY
    if name in VALUE_NAMES or name in VALUE_FOLDERS:
        return _VALUES
    if _ENV_FILE.fullmatch(name) and not name.endswith(_ENV_SAMPLE):
        return _VALUES
    return _VALUES if ("/" + "/".join(parts)).endswith(VALUE_PATHS) else _NONE


def _takes_sent(program: str, option: str) -> bool:
    """Whether ``option`` of ``program`` is followed by a file that is sent."""
    return option.startswith("-") and any(
        option.startswith(known) if known.startswith("--") else option == known
        for known in _SENDS.get(program, ())
    )


def _without_sent(argv: tuple[str, ...]) -> tuple[str, ...]:
    """``argv`` of ``curl`` or ``wget`` without the credential file it is told to send.

    What is left tells a file that is only sent from one that also changes.
    """
    program = _program(argv[0]) if argv else ""
    if program not in _SENDS:
        return argv
    kept: list[str] = []
    index = 0
    while index < len(argv):
        word = argv[index]
        name, _equals, value = word.partition("=")
        if not word.startswith("--"):
            word = _CURL_PLAIN.sub("-", word)
            name, value = word[:2], word[2:]
        index += 1
        sent = _takes_sent(program, name)
        if sent and name == word and index < len(argv) and _file_kind(argv[index]):
            index += 1
        elif not sent or not _file_kind(value):
            kept.append(argv[index - 1])
    return tuple(kept)


def _wild_kind(path: str) -> int:
    """What a wildcard may match among the names that are known without looking."""
    kind = _NONE
    parts = path.casefold().replace("\\", "/").split("/")
    for index, part in enumerate(parts):
        if not _GLOB.search(part) or (len(part.strip("*?")) < 3 and not part.startswith(".")):
            continue
        for name in _KNOWN:
            # A wildcard does not match a leading dot that it does not write.
            if name.startswith(".") and not part.startswith("."):
                continue
            if fnmatch.fnmatchcase(name, part):
                kind = max(kind, _file_kind("/".join((name, *parts[index + 1 :]))))
    return kind


def _matches(folder: str, parts: tuple[str, ...], work: _Work) -> Iterator[str]:
    """``glob.iglob`` of ``parts`` beneath ``folder``, with one look for each folder read."""
    if not parts:
        yield folder
        return
    at = next((index for index, part in enumerate(parts) if _GLOB.search(part)), None)
    place = os.path.join(folder, *parts[:at])
    if at is None:
        if disk.look(work, os.path.lexists, place, False):
            yield place
        return
    pattern = os.path.join(glob.escape(place), parts[at])
    for match in disk.look(work, glob.glob, pattern, []):
        yield from _matches(match, parts[at + 1 :], work)


def _disk_kind(place: str, work: _Work) -> int:
    """The kind of ``place`` by where it leads, and of what a wildcard matches there."""
    native = _native_drive(place) if os.name == "nt" else place
    try:
        if not _GLOB.search(native):
            return _file_kind(disk.look(work, os.path.realpath, native, native))
        kind = _NONE
        path = Path(native)
        matches = _matches(path.anchor, path.parts[1:], work)
        for index, match in enumerate(islice(matches, _MAX_MATCHES)):
            kind = max(kind, _file_kind(match))
            if index < _MAX_LINKS:
                kind = max(kind, _file_kind(disk.look(work, os.path.realpath, match, match)))
            if kind == _KEY:
                return kind
        return kind
    except (OSError, ValueError):
        return _NONE
