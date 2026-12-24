"""Which files hold a key or a credential, by name, by folder and by what is inside."""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import stat
from itertools import islice

from petasos.guard.paths import _native_drive
from petasos.guard.shell_parse import _program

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
_SENDS = {
    "curl": frozenset({"-T", "--upload-file"}),
    "wget": frozenset({"--body-file", "--post-file"}),
}
_HEADER_BYTES = 4096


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
    if name in KEY_NAMES or name.endswith(KEY_SUFFIXES) or not KEY_FOLDERS.isdisjoint(parts):
        return _KEY
    if name in VALUE_NAMES or name in VALUE_FOLDERS:
        return _VALUES
    if _ENV_FILE.fullmatch(name) and not name.endswith(_ENV_SAMPLE):
        return _VALUES
    return _VALUES if ("/" + "/".join(parts)).endswith(VALUE_PATHS) else _NONE


def _without_sent(argv: tuple[str, ...]) -> tuple[str, ...]:
    """``argv`` of ``curl`` or ``wget`` without the credential file it is told to send.

    Sending ``.env`` changes nothing here, so it is not a change to a
    guardrail. The upload rule judges it (see ``uploads``), and one command is
    then one question.
    """
    options = _SENDS.get(_program(argv[0])) if argv else None
    if options is None:
        return argv
    kept: list[str] = []
    index = 0
    while index < len(argv):
        word = argv[index]
        name, _equals, value = word.partition("=")
        index += 1
        if word in options and index < len(argv) and _file_kind(argv[index]):
            index += 1
        elif name not in options or not _file_kind(value):
            kept.append(word)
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


def _holds_private_key(path: str) -> bool:
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return False
        with open(path, "rb") as handle:
            head = handle.read(_HEADER_BYTES)
    except (OSError, ValueError):
        return False
    return b"PRIVATE KEY-----" in head or head.startswith(b"PuTTY-User-Key-File")


def _opened_kind(path: str) -> int:
    """The kind of ``path`` by its name, by where it leads, and last by its first bytes.

    A file already known by name is never opened: Petasos reads no ``.env``
    and no saved token (see ``tests/test_credential_file_audit.py``).
    """
    kind = max(_file_kind(path), _file_kind(os.path.realpath(path)))
    if kind == _NONE and _holds_private_key(path):
        return _KEY
    return kind


def _disk_kind(place: str) -> int:
    native = _native_drive(place) if os.name == "nt" else place
    try:
        if not _GLOB.search(native):
            return _opened_kind(native)
        kind = _NONE
        for index, match in enumerate(islice(glob.iglob(native), _MAX_MATCHES)):
            kind = max(kind, _opened_kind(match) if index < 64 else _file_kind(match))
            if kind == _KEY:
                return kind
        return kind
    except (OSError, ValueError):
        return _NONE
