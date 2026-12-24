"""Recognise a command that sends a key or credential file to another machine.

The question is where the contents of the file go, not how the command is
spelled. Each pipeline is followed from what it reads to what it hands on:
through a pipe, a command substitution, a loop, a variable, and a copy made
earlier in the same call. A program that sends (``curl``, ``scp``, ``nc`` and
the rest of ``SENDERS``) is a finding when a key or credential file reaches
the part of it that leaves the machine.

A key that a program uses to identify itself (``ssh -i``, ``curl --key``) is
not sent, and neither is a copy between two folders of this machine. A file is
known by its name or folder, and on this disk also by the file a link leads to
and by the private-key header inside it.

It is not a sandbox. A file copied under another name by an earlier call is
known only if it is a private key, a script file is not opened, and a program
that talks to the network by itself (Python's ``requests``) is not read.
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from petasos.guard.bounds import _Work
from petasos.guard.credentials import (
    _GLOB,
    _KEY,
    _NONE,
    _PICKED,
    _VALUES,
    _disk_kind,
    _file_kind,
    _wild_kind,
)
from petasos.guard.mutations import _READERS
from petasos.guard.native_shell import _native_script, _native_shell
from petasos.guard.paths import _brace_variants, _BraceLimit, _expand_vars
from petasos.guard.pipelines import (
    _MAX_NESTING,
    _lines,
    _Part,
    _quoted_substitutions,
    _readings,
    _Spent,
)
from petasos.guard.program import _embedded, _is_code_tool, _strip_python_comments
from petasos.guard.shell_parse import (
    _assignment,
    _c_argument,
    _program,
    _Simple,
    _strip_wrappers,
)
from petasos.guard.surface import _COMMAND_TOOLS
from petasos.model import ScanFinding, Severity

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

RULE_ID = "petasos.syntactic.command.credential-upload"

_CURL = frozenset({"curl", "curlie"})
_WGET = frozenset({"wget", "wget2"})
_COPY = frozenset({"pscp", "rsync", "scp"})
_STREAM = frozenset({"nc", "ncat", "netcat", "plink", "socat", "ssh", "telnet"})
_BATCH = frozenset({"ftp", "lftp", "psftp", "sftp", "smbclient", "tftp"})
_CLOUD = frozenset({"aws", "az", "gcloud", "gsutil", "mc", "rclone", "s3cmd"})
_REQUEST = frozenset(
    {"gh", "http", "https", "invoke-restmethod", "invoke-webrequest", "irm", "iwr", "xh"}
)
SENDERS = _CURL | _WGET | _COPY | _STREAM | _BATCH | _CLOUD | _REQUEST

_SHELLS = frozenset({"ash", "bash", "dash", "ksh", "sh", "zsh"})
_SPEAKERS = frozenset({"echo", "printf"})
# What these print says nothing about the contents of the file they name.
_PASSIVE = frozenset(
    {
        "[",
        "chgrp",
        "chmod",
        "chown",
        "du",
        "fd",
        "file",
        "find",
        "ls",
        "mkdir",
        "readlink",
        "realpath",
        "rm",
        "source",
        ".",
        "ssh-add",
        "ssh-keygen",
        "stat",
        "test",
        "touch",
        "tree",
        "wc",
    }
)
_PICKERS = frozenset({"awk", "cut", "egrep", "gawk", "grep", "jq", "rg", "sed", "yq"})
_BUNDLERS = frozenset({"7z", "bsdtar", "cp", "gtar", "rsync", "scp", "tar", "zip"})
_DECLARE = frozenset({"declare", "export", "local", "readonly", "typeset"})

# An option whose value names what the program uses, not what it sends.
_IDENTITY = re.compile(
    r"-i|-E|--?[a-z0-9-]*(?:cert|key|ca-?cert|capath|identity|kubeconfig|env-file|netrc|config"
    r"|credentials?|passw(?:or)?d|cookie-jar)[a-z0-9-]*"
)
# curl: options with a value. Those in ``_CURL_KEEPS`` name a local file or a setting.
_CURL_VALUED = frozenset("AbcCdDeEFHKmoPQrtTuUwxXyYz")
_CURL_KEEPS = frozenset("cCDEKmoPQrtwxXyYz")
_CURL_IDENTIFIES = frozenset("AbeHuU")
_CURL_IDENTIFIES_LONG = re.compile(
    r"--(?:proxy-)?(?:header|user|cookie|user-agent|referer)|--oauth2-bearer"
)
_CURL_KEEPS_LONG = re.compile(
    r"--(?:proxy-)?(?:cert|key|cacert|capath|pass|pinnedpubkey|crlfile)(?:-type)?"
    r"|--(?:config|cookie-jar|dump-header|netrc-file|output|output-dir|pubkey|stderr|trace"
    r"|trace-ascii|write-out)"
)
_CURL_FILE = re.compile(r"(?:^[\w.-]*@|[=,][@<])([^;]+)")
_WGET_IDENTIFIES = re.compile(r"--(?:header|user|password|http-\w+)")
_COPY_VALUED = {
    "scp": frozenset("cDFiJloPSX"),
    "pscp": frozenset({"P", "i", "l"}),
    "rsync": frozenset("BefMT"),
}
_RSYNC_VALUED = re.compile(
    r"--(?:rsh|exclude|include|filter|exclude-from|include-from|password-file|log-file|temp-dir"
    r"|backup-dir|partial-dir|link-dest|compare-dest|copy-dest|chmod|chown|bwlimit|port|suffix)"
)
_REMOTE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+://|(?![A-Za-z]:(?:[\\/]|$))[^/\\]+:")
_VARIABLE = re.compile(r"\$\{?!?([A-Za-z_][A-Za-z0-9_]*)")
_SOCKET = ("/dev/tcp/", "/dev/udp/")


@dataclass(frozen=True, slots=True)
class _Flow:
    """What a program hands on: a credential's contents, its name, or plain words."""

    content: int = _NONE
    named: int = _NONE
    said: str = ""

    def joined(self, other: _Flow) -> _Flow:
        said = " ".join(text for text in (self.said, other.said) if text)
        return _Flow(max(self.content, other.content), max(self.named, other.named), said)

    @property
    def any(self) -> int:
        """The contents, or the name when the text is only a listing."""
        return self.content or self.named


_EMPTY = _Flow()


class _Found(Exception):
    """A credential reached a program that sends it."""


def upload_finding(tool: str, params: Mapping[str, object]) -> ScanFinding | None:
    """The finding for a tool call that sends a key or credential file, or ``None``."""
    program = _sender(tool, params)
    if program is None:
        return None
    return ScanFinding(
        rule_id=RULE_ID,
        finding_type="command",
        severity=Severity.HIGH,
        confidence=0.95,
        message=f"Sends a key or credential file to another machine ({program}).",
        scanner_name="tool_guard",
    )


def _sender(
    tool: str,
    params: Mapping[str, object],
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
) -> str | None:
    """The program that sends a credential when ``tool`` runs with ``params``."""
    folder = next(
        (v for v in (params.get("workdir"), params.get("cwd")) if isinstance(v, str) and v),
        "",
    )
    start = os.path.join(os.getcwd() if cwd is None else cwd, folder)
    known = os.environ if env is None else env
    texts: list[str | tuple[str, ...]] = []
    if _is_code_tool(tool):
        for key in ("code", "script", "command", "input"):
            code = params.get(key)
            if isinstance(code, str):
                texts.extend(_embedded(_strip_python_comments(code), code)[0])
    else:
        keys: tuple[str, ...] = ("command", "cmd")
        if _program(tool) in _COMMAND_TOOLS or tool in _COMMAND_TOOLS:
            keys = (*keys, "code", "input", "script")
        for key in keys:
            value = params.get(key)
            if isinstance(value, str):
                texts.append(value)
            elif isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
                texts.append(tuple(value))
    work = _Work()
    # The disk is asked only about a call that holds a sending program.
    for text in texts:
        for commands in _readings(text):
            reader = _Reader(known, start, work)
            sent = reader.judge(commands)
            if sent is None and reader.sender:
                sent = _Reader(known, start, work, disk=True).judge(commands)
            if sent is not None:
                return sent
    return None


class _Reader:
    """Follow one reading of one tool call from what it reads to what it sends."""

    def __init__(
        self, env: Mapping[str, str], folder: str, work: _Work, *, disk: bool = False
    ) -> None:
        self.env = dict(env)
        self.home = env.get("HOME") or os.path.expanduser("~")
        self.folder = folder
        self.work = work
        self.disk = disk
        # Variables and files that hold a credential because of an earlier command.
        self.names: dict[str, int] = {}
        self.files: dict[str, int] = {}
        self.sender = ""
        self.batch = False
        self.socket = False
        self.depth = 0

    def judge(self, commands: Sequence[_Simple]) -> str | None:
        try:
            self._run(_lines(commands), _EMPTY)
        except _Found:
            return self.sender
        except _Spent:
            # Unread text is not waved through when something in the call sends.
            return self.sender or None
        return None

    def _text(self, text: str, fed: _Flow = _EMPTY) -> _Flow:
        """Commands written inside a word: a script, or a quoted substitution."""
        if self.depth >= _MAX_NESTING or not self.work.spend_path(len(text)):
            raise _Spent
        self.depth += 1
        flow = _EMPTY
        for commands in _readings(text):
            flow = flow.joined(self._run(_lines(commands), fed))
        self.depth -= 1
        return flow

    def _run(self, lines: list[list[_Part]], fed: _Flow) -> _Flow:
        flows = []
        for line in lines:
            flow = fed
            for part in line:
                flow = self._part(part, flow)
            flows.append(flow)
        return _Flow(
            max((flow.content for flow in flows), default=_NONE),
            max((flow.named for flow in flows), default=_NONE),
            " ".join(flow.said for flow in flows if flow.said),
        )

    def _part(self, part: _Part, fed: _Flow) -> _Flow:
        if not self.work.spend_words(len(part.words) + len(part.assigned) + 1):
            raise _Spent
        for word in part.inputs:
            fed = fed.joined(_Flow(self._file(word)))
        loose = self._run(part.inner, _EMPTY)
        for name, value in part.assigned:
            self._assign(name, value, loose)
        flow = self._run(part.body, fed)
        words = [self._carried(word) for word in part.words]
        argv, assigned = _strip_wrappers(tuple(part.words))
        for name, value in assigned:
            self._assign(name, value, loose)
        if argv:
            flow = flow.joined(self._command(argv, words[len(words) - len(argv) :], fed, loose))
        elif not part.body:
            flow = _Flow(max(fed.content, loose.content), loose.named)
        for target in part.writes:
            if target.startswith(_SOCKET):
                self.sender = self.sender or "/dev/tcp"
                self.socket = True
                if flow.content:
                    raise _Found
            elif self.socket and flow.content and target.isdigit() and target not in {"1", "2"}:
                raise _Found
            elif flow.content:
                self._keep(target, flow.content)
        self.socket = self.socket or any(word.startswith(_SOCKET) for word in part.inputs)
        return flow

    def _command(
        self, argv: tuple[str, ...], held: list[_Flow], fed: _Flow, loose: _Flow
    ) -> _Flow:
        """What the program hands on. Raises ``_Found`` when it sends a credential."""
        program = _program(argv[0])
        carried = loose
        for item in held[1:]:
            carried = carried.joined(item)
        if program in {"cd", "pushd"}:
            if len(argv) > 1 and argv[-1] != "-":
                self.folder = self._place(argv[-1])
            return _EMPTY
        if program in _DECLARE:
            for word in argv[1:]:
                name, value, whole = _assignment(word)
                if whole and name is not None and value is not None:
                    self._assign(name, value, loose)
            return _EMPTY
        if program in {"mapfile", "read", "readarray"}:
            for word in argv[1:]:
                self._hold(word, max(fed.any, carried.any))
            return _EMPTY
        if program in {"for", "select"} and len(argv) > 1:
            self._loop(argv[1], argv[3:], carried)
            return _EMPTY
        if program in SENDERS or (program == "openssl" and "s_client" in argv):
            return self._send(program, argv, held, fed, loose, _NONE)
        if program in _SPEAKERS:
            said = " ".join(argv[1:])
            named = max((self._file(word) for word in said.split()), default=_NONE)
            return _Flow(carried.content, named, said)
        script = self._script(program, argv)
        if script is not None:
            return self._text(script, fed)
        if program == "python":
            code = _c_argument(argv)
            if code is not None:
                for text in _embedded(_strip_python_comments(code), code)[0]:
                    self._text(text)
        elif program in _SHELLS and fed.said:
            return self._text(fed.said)
        if program in self._verbs() and any(self._file(word) >= _VALUES for word in argv[1:]):
            raise _Found
        return self._ordinary(program, argv, held, fed, carried)

    def _verbs(self) -> frozenset[str]:
        # The lines of a here-document handed to ``sftp`` read as commands of their own.
        return frozenset({"mput", "put", "reput", "send"}) if self.batch else frozenset()

    @staticmethod
    def _script(program: str, argv: tuple[str, ...]) -> str | None:
        if program == "eval":
            return " ".join(argv[1:])
        if program in _SHELLS:
            return _c_argument(argv)
        shell = _native_shell(argv[0])
        return None if shell is None else _native_script(shell, argv)

    def _ordinary(
        self,
        program: str,
        argv: tuple[str, ...],
        held: list[_Flow],
        fed: _Flow,
        carried: _Flow,
    ) -> _Flow:
        """A program that sends nothing itself: what it prints, writes, or starts."""
        named = carried.named
        for index in range(1, len(argv)):
            word = argv[index]
            started = _program(word)
            if started in SENDERS or started in _SHELLS:
                # ``xargs scp``, ``find -exec curl``, ``torsocks nc``.
                items = max(named, fed.any if program in {"parallel", "xargs"} else _NONE)
                rest = argv[index:]
                if started in SENDERS:
                    self._send(started, rest, held[index:], fed, _EMPTY, items)
                else:
                    script = _c_argument(rest)
                    if script is not None:
                        self._text(script, fed.joined(_Flow(items, items)))
                break
            if program not in _READERS and self._identifies(argv, index):
                continue
            named = max(named, *(self._file(p, program in _BUNDLERS) for p in _pieces(word)))
        content = max(named, carried.content, fed.content)
        if program in _PASSIVE and not any(word.startswith("-exec") for word in argv):
            return _Flow(_NONE, max(named, fed.named))
        if program in _PICKERS and content == _VALUES:
            content = _PICKED
        if content and program not in _READERS:
            for word in argv[1:]:
                for piece in _pieces(word):
                    if not piece.startswith("-"):
                        self._keep(piece, content)
        return _Flow(content, max(named, fed.named))

    @staticmethod
    def _identifies(argv: tuple[str, ...], index: int) -> bool:
        """Whether the word is the value of an option that names what a program uses."""
        word = argv[index]
        if word.startswith("-") and "=" in word:
            return _IDENTITY.fullmatch(word.partition("=")[0]) is not None
        return _IDENTITY.fullmatch(argv[index - 1]) is not None and index > 1

    # What leaves the machine, one family of programs at a time.

    def _send(
        self,
        program: str,
        argv: tuple[str, ...],
        held: list[_Flow],
        fed: _Flow,
        loose: _Flow,
        items: int,
    ) -> _Flow:
        """``items`` is what the names another program supplies to ``argv`` lead to."""
        self.sender = program
        if program in _COPY:
            sent = self._copies(program, argv, held, fed, loose, items)
        elif program in _BATCH:
            sent = self._batches(argv, held, fed, loose, items)
        elif program in _CLOUD:
            sent = self._stores(argv, held, loose, items)
        else:
            # Standard input goes out, whatever else the words say.
            sent = bool(fed.content or loose.content) or items >= _VALUES
            if program in _CURL:
                sent = sent or self._curl(argv, held)
            elif program in _WGET:
                sent = sent or self._wget(argv, held)
            elif program in _REQUEST:
                sent = sent or self._requests(program, argv, held)
            else:
                sent = sent or self._streams(program, argv, held)
        if sent:
            raise _Found
        local = (word[7:] for word in argv[1:] if word.startswith("file://"))
        return _Flow(max((self._file(word) for word in local), default=_NONE))

    def _curl(self, argv: tuple[str, ...], held: list[_Flow]) -> bool:
        index = 1
        while index < len(argv):
            word = argv[index]
            at = index
            index += 1
            value: str | None = word
            role = "data"
            if word.startswith("--"):
                name, glued, rest = word.partition("=")
                if _CURL_KEEPS_LONG.fullmatch(name):
                    role = "keeps"
                elif _CURL_IDENTIFIES_LONG.fullmatch(name):
                    role = "identifies"
                elif name.startswith("--up"):
                    role = "file"
                else:
                    value = rest
                    glued = "="
                if role != "data":
                    value = rest if glued else None
            elif word.startswith("-") and len(word) > 1:
                for place, letter in enumerate(word[1:], start=2):
                    if letter in _CURL_VALUED:
                        value = word[place:] or None
                        role = (
                            "file"
                            if letter == "T"
                            else "keeps"
                            if letter in _CURL_KEEPS
                            else "identifies"
                            if letter in _CURL_IDENTIFIES
                            else "data"
                        )
                        break
                else:
                    continue
            if value is None:
                if index >= len(argv):
                    break
                value, at = argv[index], index
                index += 1
            if role == "keeps":
                continue
            # A header may carry the one value it exists to carry, not a file.
            if held[at].content > (_PICKED if role == "identifies" else _NONE):
                return True
            if role == "file" and self._file(value) >= _VALUES:
                return True
            if "://" not in value and any(
                self._file(name) >= _VALUES
                for match in _CURL_FILE.findall(value)
                for name in match.split(",")
            ):
                return True
        return False

    def _wget(self, argv: tuple[str, ...], held: list[_Flow]) -> bool:
        for index, word in enumerate(argv[1:], start=1):
            name, glued, rest = word.partition("=")
            if name.startswith(("--post-f", "--body-f")):
                value = rest if glued else (*argv, "")[index + 1]
                if self._file(value) >= _VALUES:
                    return True
            named = _WGET_IDENTIFIES.fullmatch(name) or _WGET_IDENTIFIES.fullmatch(argv[index - 1])
            if held[index].content > (_PICKED if named else _NONE):
                return True
        return False

    def _requests(self, program: str, argv: tuple[str, ...], held: list[_Flow]) -> bool:
        if program == "gh":
            uploads = argv[1:3] in {
                ("gist", "create"),
                ("gist", "edit"),
                ("release", "create"),
                ("release", "upload"),
            }
            return uploads and any(self._file(word) >= _VALUES for word in argv[3:])
        for index, word in enumerate(argv[1:], start=1):
            if held[index].content > _PICKED:
                return True
            if argv[index - 1].casefold().startswith("-inf") and self._file(word) >= _VALUES:
                return True
            _, sign, path = word.rpartition("@")
            if sign and "://" not in word and self._file(path) >= _VALUES:
                return True
        return False

    def _streams(self, program: str, argv: tuple[str, ...], held: list[_Flow]) -> bool:
        limit = _PICKED if program in {"plink", "ssh"} else _NONE
        if any(item.content > limit for item in held[1:]):
            return True
        for index, word in enumerate(argv[1:], start=1):
            if program == "socat":
                kind, _, rest = word.partition(":")
                if kind.casefold() in {"file", "gopen", "open"}:
                    if self._file(rest.partition(",")[0]) >= _VALUES:
                        return True
                elif kind.casefold() in {"exec", "system"} and self._text(rest).content:
                    return True
            elif program in {"nc", "ncat", "netcat"}:
                runs = argv[index - 1] in {"-c", "-e", "--exec", "--sh-exec"}
                if runs and self._text(word).content:
                    return True
        return False

    def _copies(
        self,
        program: str,
        argv: tuple[str, ...],
        held: list[_Flow],
        fed: _Flow,
        loose: _Flow,
        items: int,
    ) -> bool:
        """Whether a local credential comes before a destination on another machine."""
        kind = max(items, loose.any)
        listed = any(word.startswith("--files-from") for word in argv)
        if listed:
            kind = max(kind, fed.any)
        index = 1
        while index < len(argv):
            word = argv[index]
            index += 1
            if word.startswith("--"):
                index += _RSYNC_VALUED.fullmatch(word) is not None
                continue
            if word.startswith("-") and len(word) > 1:
                index += word[-1] in _COPY_VALUED[program]
                continue
            plain = _expand_vars(word, self.env)
            # A destination that cannot be read may be another machine.
            if _REMOTE.match(plain) or (kind and "$" in plain):
                if kind >= _VALUES:
                    return True
                continue
            kind = max(kind, self._file(word, True), held[index - 1].any)
        return False

    def _batches(
        self, argv: tuple[str, ...], held: list[_Flow], fed: _Flow, loose: _Flow, items: int
    ) -> bool:
        self.batch = True
        if max(items, loose.content, fed.content) >= _VALUES:
            return True
        if fed.named >= _VALUES and "put" in fed.said:
            return True
        puts = any(word in {"put", "mput"} for word in argv)
        for index, word in enumerate(argv[1:], start=1):
            if held[index].content or (
                (puts or " " in word)
                and not self._identifies(argv, index)
                and any(self._file(token.strip(";,'\"")) >= _VALUES for token in word.split())
            ):
                return True
        return False

    def _stores(self, argv: tuple[str, ...], held: list[_Flow], loose: _Flow, items: int) -> bool:
        kind = max(items, loose.any)
        for index, word in enumerate(argv[1:], start=1):
            upload = argv[index - 1] in {"--body", "--file", "-f"}
            if _REMOTE.match(_expand_vars(word, self.env)):
                if kind >= _VALUES:
                    return True
            elif upload or not self._identifies(argv, index):
                kind = max(kind, held[index].content, self._file(word, True))
                if upload and kind >= _VALUES:
                    return True
        return kind >= _VALUES and argv[1:2] == ("s3cmd",)

    # What a word names.

    def _loop(self, name: str, words: Iterable[str], carried: _Flow) -> None:
        listed = list(words)
        held = next((word for word in listed if self._file(word)), None)
        if held is not None or listed:
            self.env[name] = held if held is not None else listed[0]
        self._hold(name, carried.any)

    def _assign(self, name: str, value: str, loose: _Flow) -> None:
        self.env[name] = _expand_vars(value, self.env)
        self._hold(name, max(loose.any, self._carried(value).any))

    def _hold(self, name: str, kind: int) -> None:
        if kind:
            self.names[name] = max(kind, self.names.get(name, _NONE))

    def _keep(self, word: str, kind: int) -> None:
        place = self._place(word)
        self.files[place] = max(kind, self.files.get(place, _NONE))

    def _carried(self, word: str) -> _Flow:
        """The contents a word holds through its variables and quoted substitutions."""
        if "$" not in word:
            return _EMPTY
        kind = max((self.names.get(n, _NONE) for n in _VARIABLE.findall(word)), default=_NONE)
        flow = _Flow(kind)
        for script in _quoted_substitutions(word):
            inner = self._text(script)
            flow = flow.joined(_Flow(inner.content, inner.named))
        return flow

    def _place(self, word: str) -> str:
        """The absolute path ``word`` spells, without looking at the disk."""
        text = _expand_vars(word, self.env)
        if text == "~" or text.startswith(("~/", "~\\")):
            text = self.home + text[1:]
        return posixpath.normpath(os.path.join(self.folder, text).replace("\\", "/"))

    def _file(self, word: str, bundles: bool = False) -> int:
        """What kind of credential ``word`` names. ``bundles`` takes in whole folders."""
        if not word or word == "-":
            return _NONE
        if not self.work.spend_path(len(word) + len(self.folder)):
            raise _Spent
        try:
            variants = _brace_variants(word) if "{" in word else [word]
        except _BraceLimit as error:
            raise _Spent from error
        kind = max((self.names.get(n, _NONE) for n in _VARIABLE.findall(word)), default=_NONE)
        for variant in variants:
            place = self._place(variant)
            kind = max(kind, _file_kind(place), self.files.get(place, _NONE))
            if _GLOB.search(variant):
                kind = max(kind, _wild_kind(place))
            if bundles and _above(place, self.home):
                kind = _KEY
            if self.disk and kind < _VALUES:
                kind = max(kind, _disk_kind(place))
        return kind


def _above(place: str, home: str) -> bool:
    """Whether ``place`` is the home folder or a folder that holds it."""
    inside = posixpath.normpath(home.replace("\\", "/")).casefold() + "/"
    return inside.startswith(place.rstrip("/").casefold() + "/")


def _pieces(word: str) -> list[str]:
    """The paths one word of an ordinary program may spell: ``if=x``, ``-f/tmp/x``."""
    found = [] if word.startswith("-") else [word]
    if "=" in word:
        found.append(word.partition("=")[2])
    elif word.startswith("-"):
        starts = [at for at in (word.find("/"), word.find("~")) if at > 0]
        found.append(word[min(starts) :] if starts else "")
    return found
