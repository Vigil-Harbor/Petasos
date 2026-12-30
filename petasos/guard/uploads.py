# One file: following what a command reads to the program that sends it.
"""Recognise a command that sends a key or credential file to another machine.

The question is where the contents of the file go, not how the command is
spelled. Each pipeline is followed from what it reads to what it hands on:
through a pipe, a command substitution, a here-document, ``>( )``, a loop, a
variable, and a copy made earlier in the same call. A program that sends
(``curl``, ``scp``, ``nc`` and the rest of ``SENDERS``) is a finding when a key
or credential file reaches the part of it that leaves the machine.

A key that a program uses to identify itself (``ssh -i``, ``curl --key``) is
not sent, and neither is a copy between two folders of this machine. A file is
known by its name or folder, and on this disk also by where a link leads. No
file is opened to decide.

It is not a sandbox. A file copied under another name by an earlier call is not
known, a script file is not read, and neither is a program that talks to the
network by itself (Python's ``requests``).
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass
from itertools import islice
from typing import TYPE_CHECKING, NamedTuple

from petasos.guard import disk
from petasos.guard.bounds import _TOO_LONG, _Work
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
from petasos.guard.paths import _brace_variants, _BraceLimit, _expand_vars, _written_paths
from petasos.guard.pipelines import (
    _MAX_NESTING,
    _document_text,
    _lines,
    _Part,
    _quoted_substitutions,
    _readings,
    _Spent,
)
from petasos.guard.program import _embedded, _is_code_tool, _strip_python_comments
from petasos.guard.search_predicates import _fd_selection, _find_selection, _Search
from petasos.guard.shell_parse import (
    _assignment,
    _c_argument,
    _find_starts,
    _program,
    _Simple,
    _strip_wrappers,
)
from petasos.guard.surface import _COMMAND_TOOLS, GuardrailHit
from petasos.guard.typed import typed_text
from petasos.model import ScanFinding, Severity

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    # A word, its variables and folder, whether it takes in a whole folder,
    # and an optional search selection, to the protected file it reaches.
    _Own = Callable[[str, Mapping[str, str], str, bool, _Search | None], GuardrailHit | None]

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
# A quoted name may hold a comma or a semicolon.
_CURL_FORM = re.compile(r"[^=]*=[@<]")
_CURL_QUOTED = re.compile(r'[=,][@<]?"((?:[^"\\]|\\.)*)"')
_ADDRESS = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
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
_PUTS = re.compile(r"\b(?:m|re)?put\b|\bsend\b")
# Commands of ``sftp`` and its relatives that bring a file here or send none.
_FETCHES = frozenset(
    {"!", "?", "bye", "cd", "chmod", "close", "delete", "dir", "exit", "get", "glob", "help"}
    | {"lcd", "lls", "lpwd", "ls", "mget", "mkdir", "open", "pget", "progress", "pwd", "quit"}
    | {"recv", "reget", "rename", "rm", "rmdir", "user", "version"}
)
_RUNS = frozenset({"-c", "-e", "--exec", "--sh-exec"})
_VARIABLE = re.compile(r"\$\{?!?([A-Za-z_][A-Za-z0-9_]*)")
_SPLIT = re.compile(r"[\s\"'`=@:,;()<>{}|&]+")
_SOCKET = ("/dev/tcp/", "/dev/udp/")


_NAME_LIMIT = 60
# How many files the question names. One more is kept, to know that there are more.
_MAX_NAMED = 8


class _Kind(int):
    """How much of a credential a text holds, and the names of the files it is from.

    ``own`` is the first protected file among them, however many there are.
    """

    files: tuple[str, ...]
    own: GuardrailHit | None

    def __new__(cls, kind: int, files: tuple[str, ...], own: GuardrailHit | None = None) -> _Kind:
        self = super().__new__(cls, kind)
        self.files = files
        self.own = own
        return self


def _most(*kinds: int) -> int:
    """The highest of ``kinds``, with the names of the files behind all of them."""
    top = max(kinds, default=_NONE)
    if not top:
        return _NONE
    files = dict.fromkeys(name for kind in kinds for name in getattr(kind, "files", ()))
    return _Kind(top, tuple(islice(files, _MAX_NAMED + 1)), _first_own(kinds))


def _first_own(kinds: Iterable[int]) -> GuardrailHit | None:
    return next((own for kind in kinds if (own := getattr(kind, "own", None))), None)


class _Sent(NamedTuple):
    """The program that sends, and the files. None when the text ran out of budget."""

    program: str
    files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Flow:
    """What a program hands on: a credential's contents, its name, or plain words."""

    content: int = _NONE
    named: int = _NONE
    said: str = ""

    def joined(self, other: _Flow) -> _Flow:
        said = " ".join(text for text in (self.said, other.said) if text)
        return _Flow(_most(self.content, other.content), _most(self.named, other.named), said)

    @property
    def any(self) -> int:
        """The contents, or the name when the text is only a listing."""
        return self.content or self.named


_EMPTY = _Flow()


def upload_finding(tool: str, params: Mapping[str, object]) -> ScanFinding | None:
    """The finding for a tool call that sends a key or credential file, or ``None``."""
    sent = _senders(tool, params)
    if not sent:
        return None
    named = "; ".join(f"{_listed(files)} ({program})" for program, files in sent if files)
    message = f"Sends a key or credential file to another machine: {named}."
    if not named:
        message = f"Sends to another machine ({sent[0].program}) in a command too long to check."
    elif sum(len(files) for _program, files in sent) > 1:
        message = f"Sends key or credential files to another machine: {named}."
    if named and not sent[-1].files:
        message += " The rest of the command is too long to check."
    return ScanFinding(
        rule_id=RULE_ID,
        finding_type="command",
        severity=Severity.HIGH,
        confidence=0.95,
        message=message,
        scanner_name="tool_guard",
    )


def own_file_sent(
    tool: str,
    params: Mapping[str, object],
    env: Mapping[str, str],
    folder: str,
    own: _Own,
    work: _Work,
    command_tools: frozenset[str] = _COMMAND_TOOLS,
) -> GuardrailHit | None:
    """The protected file ``tool`` sends, by whatever way its contents get there.

    ``own`` tells which file is protected. A command that sends and was too long to
    follow to the end is a question, for it may send one too. Every reading spends
    what the recognition has left in ``work``.
    """
    found, unread = _followed(tool, params, env, folder, work, own, command_tools)
    hit = _first_own(found.values())
    return hit or (GuardrailHit("settings", _TOO_LONG) if unread else None)


def _listed(files: tuple[str, ...]) -> str:
    more = " and others" if len(files) > _MAX_NAMED else ""
    return ", ".join(files[:_MAX_NAMED]) + more


def _senders(
    tool: str,
    params: Mapping[str, object],
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
) -> list[_Sent]:
    """Each program that sends a credential, and which, when ``tool`` runs with ``params``."""
    typed = typed_text(tool, params)
    if typed is not None:
        tool, params = "terminal", {"command": typed}
    folder = next(
        (v for v in (params.get("workdir"), params.get("cwd")) if isinstance(v, str) and v),
        "",
    )
    start = os.path.join(os.getcwd() if cwd is None else cwd, folder)
    known = os.environ if env is None else env
    found, unread = _followed(tool, params, known, start, _Work())
    sent = [_Sent(program, getattr(kind, "files", ())) for program, kind in found.items()]
    return [*sent, _Sent(unread, ())] if unread else sent


def _followed(
    tool: str,
    params: Mapping[str, object],
    env: Mapping[str, str],
    start: str,
    work: _Work,
    own: _Own | None = None,
    command_tools: frozenset[str] = _COMMAND_TOOLS,
) -> tuple[dict[str, int], str]:
    """What each program sends, and one that sends in a text that ran out of budget."""
    texts: list[str | tuple[str, ...]] = []
    if _is_code_tool(tool):
        for key in ("code", "script", "command", "input"):
            code = params.get(key)
            if isinstance(code, str):
                texts.extend(_embedded(_strip_python_comments(code), code)[0])
    else:
        keys: tuple[str, ...] = ("command", "cmd")
        if _program(tool) in command_tools or tool in command_tools:
            keys = (*keys, "code", "input", "script")
        for key in keys:
            value = params.get(key)
            if isinstance(value, str):
                texts.append(value)
            elif isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
                texts.append(tuple(value))
    found: dict[str, int] = {}
    unread = ""
    for text in texts:
        for commands in _readings(text):
            if not _way_out(commands):
                continue
            reader = _Reader(env, start, work, found, own=own)
            unread = unread or reader.judge(commands)
            if reader.sender:
                # The disk is asked only about a call that holds a sending program.
                reader = _Reader(env, start, work, found, own=own, disk=True)
                unread = unread or reader.judge(commands)
    return found, unread


class _Reader:
    """Follow one reading of one tool call from what it reads to what it sends."""

    def __init__(
        self,
        env: Mapping[str, str],
        folder: str,
        work: _Work,
        found: dict[str, int],
        *,
        own: _Own | None = None,
        disk: bool = False,
    ) -> None:
        self.env = dict(env)
        # The variables this text sets. Only they are spelled out for a person to
        # read: the value of any other could be a secret itself.
        self.set: dict[str, str] = {}
        self.home = env.get("HOME") or os.path.expanduser("~")
        self.folder = folder
        self.work = work
        self.disk = disk
        self.own = own
        # What each program sends. The readings of one call share it.
        self.found = found
        # Variables and files that hold a credential because of an earlier command.
        self.names: dict[str, int] = {}
        self.files: dict[str, int] = {}
        # What the items of a loop name, under the loop's variable.
        self.items: dict[str, int] = {}
        self.sender = ""
        self.searching = False
        self.substituted = False
        self.onward: list[list[_Part]] = []
        self.batch = False
        self.socket = False
        self.depth = 0

    def judge(self, commands: Sequence[_Simple]) -> str:
        """Note what is sent. Returns a program that sends when not all could be read."""
        try:
            flow = self._run(_lines(commands), _EMPTY)
            self._run(self.onward, flow)
        except _Spent:
            # Unread text is not waved through when something in the call sends.
            return self.sender or (_way_out(commands) if self.searching else _may_send(commands))
        return ""

    def _leaves(self, program: str, kind: int) -> None:
        self.found[program] = _most(self.found.get(program, _NONE), kind)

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
            _most(*(flow.content for flow in flows)),
            _most(*(flow.named for flow in flows)),
            " ".join(flow.said for flow in flows if flow.said),
        )

    def _part(self, part: _Part, fed: _Flow) -> _Flow:
        if not self.work.spend_words(len(part.words) + len(part.assigned) + 1):
            raise _Spent
        for word in part.inputs:
            fed = fed.joined(_Flow(self._file(word)))
        for text in part.documents:
            fed = fed.joined(self._carried(_document_text(text)))
        loose = self._run(part.inner, _EMPTY)
        if part.body:
            # ``done < <(cat a)``: a group has no words, so it can only read this.
            fed = fed.joined(_Flow(loose.content, loose.named))
        for name, value in part.assigned:
            self._assign(name, value, loose)
        flow = self._run(part.body, fed)
        words = [self._carried(word) for word in part.words]
        argv, assigned = _strip_wrappers(tuple(part.words))
        for name, value in assigned:
            self._assign(name, value, loose)
        if argv:
            # The reader lifts an unquoted substitution out of its word, so the word
            # left behind no longer says what the program will be handed.
            outer, self.substituted = self.substituted, bool(part.inner)
            try:
                said = words[len(words) - len(argv) :]
                flow = flow.joined(self._command(argv, said, fed, loose))
            finally:
                self.substituted = outer
        elif not part.body:
            flow = _Flow(_most(fed.content, loose.content), loose.named)
        if part.words == ["exec"]:
            # ``exec > >(nc host 1)``: what the later commands print goes there.
            self.onward = part.feeds
        elif part.feeds:
            into = self._run(part.feeds, flow)
            flow = _Flow(_most(flow.content, into.content), flow.named, flow.said)
        for target in part.writes:
            if target.startswith(_SOCKET):
                self.sender = self.sender or "/dev/tcp"
                self.socket = True
                if flow.content:
                    self._leaves("/dev/tcp", flow.content)
            elif self.socket and flow.content and target.isdigit() and target not in {"1", "2"}:
                self._leaves("/dev/tcp", flow.content)
            elif flow.content:
                self._keep(target, flow.content)
        self.socket = self.socket or any(word.startswith(_SOCKET) for word in part.inputs)
        return flow

    def _command(
        self, argv: tuple[str, ...], held: list[_Flow], fed: _Flow, loose: _Flow
    ) -> _Flow:
        """What the program hands on. Notes a credential that it sends."""
        program = _program(argv[0])
        carried = loose
        for item in held[1:]:
            carried = carried.joined(item)
        if program in {"cd", "pushd"}:
            if len(argv) > 1 and argv[-1] != "-":
                self.folder = self._directory(argv[-1])
            return _EMPTY
        if program in _DECLARE:
            for word in argv[1:]:
                name, value, whole = _assignment(word)
                if whole and name is not None and value is not None:
                    self._assign(name, value, loose)
            return _EMPTY
        if program in {"mapfile", "read", "readarray"}:
            for word in argv[1:]:
                self._hold(word, _most(fed.any, carried.any))
            return _EMPTY
        if program in {"for", "select"} and len(argv) > 1:
            self._loop(argv[1], argv[3:], carried)
            return _EMPTY
        if program in SENDERS or (program == "openssl" and "s_client" in argv):
            return self._send(program, argv, held, fed, loose, _NONE)
        if program in _SPEAKERS:
            said = " ".join(argv[1:])
            named = _most(*(self._file(word) for word in said.split()))
            return _Flow(carried.content, named, said)
        script = self._script(program, argv)
        if script is not None:
            return self._text(script, fed)
        if program == "python":
            try:
                code = _c_argument(argv)
            except ValueError:
                code = None  # ``python -c`` with nothing after it runs nothing.
            if code is not None:
                for text in _embedded(_strip_python_comments(code), code)[0]:
                    self._text(text)
        elif program in _SHELLS and fed.said:
            return self._text(fed.said)
        if program in self._verbs():
            kind = self._named(argv[1:])
            if kind:
                self._leaves(self.sender, kind)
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
        search_program = "fd" if program == "fdfind" else program
        roots, terms, base = _search_terms(search_program, argv)
        selection = None
        # As written: a variable the shell fills in may be split into several words
        # or matched against file names first, and the reader cannot tell which.
        search_words = [argv[index] for index in sorted(terms)]
        if search_program == "find":
            selection = _find_selection(search_words, roots)
            execution = next((i for i, word in enumerate(argv) if word in _FIND_RUNS), None)
            if execution is not None:
                end = next(
                    (i for i in range(execution + 1, len(argv)) if argv[i] in {";", "+"}), None
                )
                # Another expression after an action may select different names.
                if end != len(argv) - 1:
                    selection = _Search("find", unsure=True)
        elif search_program == "fd":
            selection = _fd_selection(search_words, _FD_VALUES, _FD_SHORT_VALUES)
        if selection is not None and self.substituted:
            # A predicate the shell writes at run time is not one this reader can test.
            selection = _Search(search_program, unsure=True)
        for index in terms:
            for piece in _pieces(argv[index]):
                text = _expand_vars(piece, self.env)
                if not self.work.spend_path(len(text)):
                    raise _Spent
                kind = max(_file_kind(text), _wild_kind(text))
                if kind:
                    named = _most(named, _Kind(kind, (self._shown(piece),)))
        # A predicate describes a name, not where it stands. Only the search
        # roots can supply file identity, and nested senders need it already.
        folder = self._directory(base) if base is not None else self.folder
        places = [self._place(root, folder=folder) for root in roots]
        for place in places:
            kind = _file_kind(place)
            if kind:
                named = _most(named, _Kind(kind, (self._shown(place),)))
        for root in roots:
            named = self._marked(named, root, True, folder=folder, selection=selection)
        for index in range(1, len(argv)):
            word = argv[index]
            if index in terms:
                continue
            started = _program(word)
            if started in SENDERS or started in _SHELLS:
                # ``xargs scp``, ``find -exec curl``, ``torsocks nc``.
                items = _most(named, fed.any if program in {"parallel", "xargs"} else _NONE)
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
            named = _most(named, *(self._file(p, program in _BUNDLERS) for p in _pieces(word)))
        content = _most(named, carried.content, fed.content)
        if program in (_PASSIVE | {"fdfind"}) and not any(
            word.startswith("-exec") for word in argv
        ):
            return _Flow(_NONE, _most(named, fed.named))
        if program in _PICKERS and content == _VALUES:
            content = _Kind(_PICKED, getattr(content, "files", ()), _first_own([content]))
        if content and program not in _READERS:
            for word in argv[1:]:
                for piece in _pieces(word):
                    if not piece.startswith("-"):
                        self._keep(piece, content)
        return _Flow(content, _most(named, fed.named))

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
            sent = self._stores(argv, held, fed, loose, items)
        else:
            # Standard input goes out, whatever else the words say.
            sent = _most(fed.content, loose.content, _over(items, _PICKED))
            if program in _CURL:
                sent = _most(sent, self._curl(argv, held))
            elif program in _WGET:
                sent = _most(sent, self._wget(argv, held))
            elif program in _REQUEST:
                sent = _most(sent, self._requests(program, argv, held))
            else:
                sent = _most(sent, self._streams(program, argv, held))
        if sent:
            self._leaves(program, sent)
        local = (word[7:] for word in argv[1:] if word.startswith("file://"))
        return _Flow(_most(*(self._file(word) for word in local)))

    def _named(self, words: Iterable[str]) -> int:
        """The kind of the whole key and credential files in ``words``, or none."""
        return _most(*(kind for word in words if (kind := self._file(word)) >= _VALUES))

    # Each of these returns the kind of what is sent, or none.

    def _curl(self, argv: tuple[str, ...], held: list[_Flow]) -> int:
        sent = _NONE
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
                elif name == "--form-string":
                    role = "text"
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
            sent = _most(sent, _over(held[at].content, _PICKED if role == "identifies" else _NONE))
            if role == "file":
                sent = _most(sent, self._named([value]))
            if role != "text" and not _ADDRESS.match(value):
                quoted = _CURL_QUOTED.findall(value) if _CURL_FORM.match(value) else []
                names = [re.sub(r"\\(.)", r"\1", name) for name in quoted]
                for listed in _CURL_FILE.findall(value):
                    names += [listed, *listed.split(",")] if "," in listed else [listed]
                sent = _most(sent, self._named(names))
        return sent

    def _wget(self, argv: tuple[str, ...], held: list[_Flow]) -> int:
        sent = _NONE
        for index, word in enumerate(argv[1:], start=1):
            name, glued, rest = word.partition("=")
            if name.startswith(("--post-f", "--body-f")):
                after = argv[index + 1] if index + 1 < len(argv) else ""
                sent = _most(sent, self._named([rest if glued else after]))
            named = _WGET_IDENTIFIES.fullmatch(name) or _WGET_IDENTIFIES.fullmatch(argv[index - 1])
            sent = _most(sent, _over(held[index].content, _PICKED if named else _NONE))
        return sent

    def _requests(self, program: str, argv: tuple[str, ...], held: list[_Flow]) -> int:
        if program == "gh":
            uploads = argv[1:3] in {
                ("gist", "create"),
                ("gist", "edit"),
                ("release", "create"),
                ("release", "upload"),
            }
            return self._named(argv[3:]) if uploads else _NONE
        sent = _NONE
        for index, word in enumerate(argv[1:], start=1):
            sent = _most(sent, _over(held[index].content, _PICKED))
            if argv[index - 1].casefold().startswith("-inf"):
                sent = _most(sent, self._named([word]))
            _, sign, path = word.rpartition("@")
            if sign and "://" not in word:
                sent = _most(sent, self._named([path]))
        return sent

    def _streams(self, program: str, argv: tuple[str, ...], held: list[_Flow]) -> int:
        limit = _PICKED if program in {"plink", "ssh"} else _NONE
        sent = _most(*(_over(item.content, limit) for item in held[1:]))
        for index, word in enumerate(argv[1:], start=1):
            if program == "socat":
                kind, _, rest = word.partition(":")
                if kind.casefold() in {"file", "gopen", "open"}:
                    sent = _most(sent, self._named([rest.partition(",")[0]]))
                elif kind.casefold() in {"exec", "system"}:
                    sent = _most(sent, self._text(rest).content)
            elif program in {"nc", "ncat", "netcat"} and argv[index - 1] in _RUNS:
                sent = _most(sent, self._text(word).content)
        return sent

    def _copies(
        self,
        program: str,
        argv: tuple[str, ...],
        held: list[_Flow],
        fed: _Flow,
        loose: _Flow,
        items: int,
    ) -> int:
        """A local credential that comes before a destination on another machine."""
        kind = _most(items, loose.any)
        listed = any(word.startswith("--files-from") for word in argv)
        if listed:
            kind = _most(kind, fed.any)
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
                    return kind
                continue
            kind = _most(kind, self._file(word, True), held[index - 1].any)
        return _NONE

    def _batches(
        self, argv: tuple[str, ...], held: list[_Flow], fed: _Flow, loose: _Flow, items: int
    ) -> int:
        self.batch = True
        sent = _over(_most(items, loose.content, fed.content), _PICKED)
        if _PUTS.search(fed.said):
            sent = _most(sent, _over(fed.named, _PICKED))
        puts = any(word in {"put", "mput"} for word in argv)
        for index, word in enumerate(argv[1:], start=1):
            sent = _most(sent, held[index].content)
            setting = argv[index - 1] == "-o" or self._identifies(argv, index)
            if not setting and (puts or _not_only_fetches(word)):
                sent = _most(sent, self._named(token.strip(";,'\"") for token in word.split()))
        return sent

    def _stores(
        self, argv: tuple[str, ...], held: list[_Flow], fed: _Flow, loose: _Flow, items: int
    ) -> int:
        # Standard input is sent by a word (``-``), a subcommand (``rcat``) or an option.
        attached = False
        kind = _most(items, loose.any, fed.content)
        for index, word in enumerate(argv[1:], start=1):
            upload = argv[index - 1] in {"--body", "--file", "-f"}
            if _REMOTE.match(_expand_vars(word, self.env)):
                if kind >= _VALUES:
                    return kind
            elif upload or not self._identifies(argv, index):
                kind = _most(kind, held[index].content, self._file(word, True))
                attached = attached or (upload and kind >= _VALUES)
        return kind if attached else _NONE

    # What a word names.

    def _loop(self, name: str, words: Iterable[str], carried: _Flow) -> None:
        listed = list(words)
        kinds = [self._file(word) for word in listed]
        if listed:
            first = next((at for at, kind in enumerate(kinds) if kind), 0)
            self.env[name] = self.set[name] = listed[first]
        self.items[name] = _most(*kinds)
        self._hold(name, carried.any)

    def _assign(self, name: str, value: str, loose: _Flow) -> None:
        self.env[name] = _expand_vars(value, self.env)
        self.set[name] = _expand_vars(value, self.set)
        self.items.pop(name, None)
        self._hold(name, _most(loose.any, self._carried(value).any))

    def _hold(self, name: str, kind: int) -> None:
        if kind:
            self.names[name] = _most(self.names.get(name, _NONE), kind)

    def _keep(self, word: str, kind: int) -> None:
        place = self._place(word)
        self.files[place] = _most(self.files.get(place, _NONE), kind)

    def _carried(self, word: str) -> _Flow:
        """The contents a word holds through its variables and quoted substitutions."""
        if "$" not in word:
            return _EMPTY
        flow = _Flow(_most(*(self.names.get(n, _NONE) for n in _VARIABLE.findall(word))))
        for script in _quoted_substitutions(word):
            inner = self._text(script)
            flow = flow.joined(_Flow(inner.content, inner.named))
        return flow

    def _directory(self, word: str) -> str:
        """A folder to enter, keeping link/.. for the ownership reader's disk lookup."""
        if not self.work.spend_path(len(word) + len(self.folder) + 16):
            raise _Spent
        return _written_paths(word, self.env, self.folder, hedge=False)[0]

    def _place(self, word: str, *, folder: str | None = None) -> str:
        """The absolute path ``word`` spells, without looking at the disk."""
        text = _expand_vars(word, self.env)
        if text == "~" or text.startswith(("~/", "~\\")):
            text = self.home + text[1:]
        folder = self.folder if folder is None else folder
        cost = len(text) + (0 if os.path.isabs(text) else len(folder) + 1)
        if not self.work.spend_path(cost):
            raise _Spent
        place = os.path.join(folder, text).replace("\\", "/")
        if os.name == "nt" and place.startswith("//./"):
            # Both prefixes name the same device, and ``normpath`` drops this one.
            place = f"//?/{place[4:]}"
        return posixpath.normpath(place)

    def _file(self, word: str, bundles: bool = False) -> int:
        """What kind of credential ``word`` names. ``bundles`` takes in whole folders."""
        if not word or word == "-":
            return _NONE
        try:
            variants = _brace_variants(word) if "{" in word else [word]
        except _BraceLimit as error:
            raise _Spent from error
        held = [
            source.get(name, _NONE)
            for name in _VARIABLE.findall(word)
            for source in (self.names, self.items)
        ]
        total = _NONE
        for variant in variants:
            place = self._place(variant)
            kind = _most(*held, self.files.get(place, _NONE))
            here = _file_kind(place)
            if _GLOB.search(variant):
                here = max(here, _wild_kind(place))
            # A device path that does not show where it leads may lead to a key.
            unplaced = disk._unplaced(_expand_vars(variant, self.env))
            if unplaced or disk._unplaced(place) or (bundles and _above(place, self.home)):
                here = _KEY
            if self.disk and max(kind, here) < _VALUES:
                here = max(here, _disk_kind(place, self.work))
                if self.work.spent:
                    raise _Spent
            if here > kind:
                kind = _Kind(here, (self._shown(variant),), _first_own([kind]))
            total = _most(total, self._marked(kind, variant, bundles) if here else kind)
        return total

    def _marked(
        self,
        kind: int,
        word: str,
        whole: bool,
        *,
        folder: str | None = None,
        selection: _Search | None = None,
    ) -> int:
        """``kind``, with the protected file that ``word`` names, or holds when ``whole``."""
        if (not kind and selection is None) or self.own is None or not self.disk:
            return kind
        self.searching = selection is not None
        own = self.own(word, self.env, self.folder if folder is None else folder, whole, selection)
        if self.work.spent:
            raise _Spent
        if own is None and kind and selection is not None:
            # The search names a key or credential file. What it finds below a folder
            # that holds a protected file may be that file under another name: a link
            # is only followed when the file is opened, and no folder is walked here.
            own = self.own(word, self.env, self.folder if folder is None else folder, whole, None)
            if self.work.spent:
                raise _Spent
        self.searching = False
        if own is not None:
            return _Kind(max(kind, _VALUES), getattr(kind, "files", ()) or (own.target,), own)
        return kind

    def _shown(self, word: str) -> str:
        """The name a person reads. The folder is part of it when the name alone says little."""
        text = _expand_vars(word, self.set).replace("\\", "/").rstrip("/")
        parts = text.split("/")
        name = parts[-1] if _file_kind(parts[-1]) else "/".join(parts[-2:])
        clean = "".join(char if char.isprintable() else "?" for char in name) or "/"
        return clean if len(clean) <= _NAME_LIMIT else clean[: _NAME_LIMIT - 1] + "\u2026"


# Search operands are read separately from predicates and command arguments.
_FIND_RUNS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FD_VALUES = frozenset(
    {
        "--and",
        "--max-results",
        "--max-depth",
        "--maxdepth",
        "--min-depth",
        "--mindepth",
        "--exact-depth",
        "--type",
        "--extension",
        "--exclude",
        "--ignore-contain",
        "--ignore-file",
        "--color",
        "--threads",
        "--batch-size",
        "--max-buffer-time",
        "--size",
        "--changed-within",
        "--change-newer-than",
        "--newer",
        "--changed-after",
        "--changed-before",
        "--change-older-than",
        "--older",
        "--owner",
        "--format",
        "--base-directory",
        "--path-separator",
        "--search-path",
    }
)
_FD_SHORT_VALUES = frozenset("dteEcjSoC")
# Options that take no value. One that is in neither list may take the next word.
_FD_FLAGS = frozenset(
    {
        "--absolute-path",
        "--case-sensitive",
        "--dereference",
        "--exact",
        "--fixed-strings",
        "--follow",
        "--full-path",
        "--glob",
        "--has-results",
        "--help",
        "--hidden",
        "--hyper",
        "--hyperlink",
        "--ignore",
        "--ignore-case",
        "--ignore-parent",
        "--ignore-vcs",
        "--list-details",
        "--literal",
        "--mount",
        "--no-follow",
        "--no-global-ignore-file",
        "--no-hidden",
        "--no-ignore",
        "--no-ignore-parent",
        "--no-ignore-vcs",
        "--no-require-git",
        "--one-file-system",
        "--print0",
        "--prune",
        "--quiet",
        "--regex",
        "--relative-path",
        "--require-git",
        "--show-errors",
        "--strip-cwd-prefix",
        "--unrestricted",
        "--version",
        "--xdev",
    }
)


def _search_terms(program: str, argv: tuple[str, ...]) -> tuple[list[str], set[int], str | None]:
    """The roots and the search-word positions, before a nested command."""
    terms: set[int] = set()
    if program == "find":
        roots = _find_starts(argv)
        for index, word in enumerate(argv[1:], 1):
            if word in _FIND_RUNS:
                break
            terms.add(index)
        return roots, terms, None
    if program != "fd":
        return [], terms, None
    roots = []
    base: str | None = None
    positional = False
    options = True
    unsure = False
    index = 1
    while index < len(argv):
        word = argv[index]
        if options and word in {"-x", "-X", "--exec", "--exec-batch"}:
            break
        terms.add(index)
        if options and word == "--":
            options = False
        elif options and word.startswith("--"):
            option, equals, value = word.partition("=")
            if option in _FD_VALUES:
                if not equals and index + 1 < len(argv):
                    index += 1
                    value = argv[index]
                    terms.add(index)
                if option == "--search-path":
                    roots.append(value)
                elif option == "--base-directory":
                    base = value
            elif (
                option in {"--strip-cwd-prefix", "--hyperlink"}
                and not equals
                and index + 1 < len(argv)
                and argv[index + 1] in {"auto", "always", "never"}
            ):
                index += 1
                terms.add(index)
            elif option not in _FD_FLAGS and not equals:
                unsure = True
        elif options and word.startswith("-"):
            # A valued short option may be attached or follow boolean flags.
            for offset, flag in enumerate(word[1:], 1):
                if flag in {"x", "X"}:
                    return _fd_roots(roots, unsure), terms - {index}, base
                if flag in _FD_SHORT_VALUES:
                    value = word[offset + 1 :]
                    if offset == len(word) - 1:
                        index += 1
                        if index < len(argv):
                            terms.add(index)
                            value = argv[index]
                    if flag == "C" and value:
                        base = value
                    break
        elif not positional:
            positional = True
        else:
            roots.append(word)
        index += 1
    return _fd_roots(roots, unsure), terms, base


def _fd_roots(roots: list[str], unsure: bool) -> list[str]:
    """Where ``fd`` searches. This folder too when a word may have been a value instead.

    After an option this reader does not know, the word it took for the pattern may
    be that option's value. The next word is then the pattern, and no folder is named.
    """
    if not roots or (unsure and "." not in roots):
        return [*roots, "."]
    return roots


# What stands for a command that the text puts together as it runs.
_BUILT = "a command it builds"


def _way_out(commands: Sequence[_Simple]) -> str:
    """What in this syntax could send, without following any file paths, or ``""``.

    Every word is checked, including commands nested after ``find`` or a
    wrapper. A program that sends, or a socket, is named before anything else.
    A shell, eval, Python, a native interpreter or a substitution can construct
    another command, so the first of those is named when nothing sends outright.
    Words are the shell's own spelling, including its quote and escape decoding.
    """
    builder = ""
    for command in commands:
        words = (
            *command.argv,
            *command.redirects,
            *command.inputs,
            *command.documents,
            *(value for _name, value in command.assignments),
        )
        for word in words:
            if word.startswith(_SOCKET):
                return "/dev/tcp"
            program = _program(word)
            if program in SENDERS:
                return program
            if builder:
                continue
            if any(mark in word for mark in ("$(", "`", "<(", ">(")):
                builder = _BUILT
            elif program in _SHELLS or program in {"eval", "python", "openssl"}:
                builder = program
            else:
                builder = _native_shell(word) or ""
    return builder


def _may_send(commands: Sequence[_Simple]) -> str:
    """What could send, in a text too long to follow that also names a credential.

    A device path that does not show where it leads counts as one. The sender
    need not start a command: one that ``find`` or ``xargs`` starts, a socket
    that output is written to, and a script handed to a shell send as well.
    """
    sender = _way_out(commands)
    if not sender:
        return ""
    for command in commands:
        words = (
            *command.argv,
            *command.redirects,
            *command.inputs,
            *command.documents,
            *(value for _name, value in command.assignments),
        )
        for word in words:
            if any(_file_kind(name) or _wild_kind(name) for name in _SPLIT.split(word) if name):
                return sender
            if disk._unplaced(word):
                return sender
    return ""


def _over(kind: int, limit: int) -> int:
    return kind if kind > limit else _NONE


def _not_only_fetches(word: str) -> bool:
    """Whether ``word`` is a line of commands for ``sftp`` that may send a file."""
    if " " not in word:
        return False
    lines = [line.split() for line in re.split(r"[;\n]|&&|\\n", word)]
    return any(line and line[0].lstrip("-@").casefold() not in _FETCHES for line in lines)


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
