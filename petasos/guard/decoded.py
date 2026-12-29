"""Read text a command holds in an encoded form.

A command that decodes text it holds itself says what it runs, so the text is
decoded here and judged. Whatever is not decoded with certainty (a file, an
unknown option, text that is not plain) gives ``None``, and stays unread.
"""

from __future__ import annotations

import base64
import re
import zlib
from typing import TYPE_CHECKING

from petasos.guard.shell_parse import _HereString, _program

if TYPE_CHECKING:
    from collections.abc import Callable

# What a decoder may be told without changing what it prints here.
_BASE64_FLAGS = frozenset({"-d", "-D", "--decode", "-i", "-di", "-id", "--ignore-garbage", "-"})
_OPENSSL_FLAGS = frozenset({"base64", "enc", "-base64", "-a", "-A", "-d"})
_XXD_FLAGS = frozenset({"-r", "-p", "-ps", "-plain", "-"})
_GZIP_FLAGS = frozenset({"-d", "-c", "-dc", "-cd", "--decompress", "--stdout", "-"})
# Characters one compressed text is unpacked to.
_MOST_UNPACKED = 1_000_000
# A control character, or one of the marks ``written`` uses.
_NOT_TEXT = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ue000-\uf8ff]")
# A call that decodes a string written in it, in the languages one command line may hold.
_CALL = re.compile(
    r"(?:(?P<b64>b64decode|decodebytes|a2b_base64|decode_base64|base64_decode|decode64|atob"
    r"|FromBase64String)|(?P<b32>b32decode)|(?P<hex>fromhex|unhexlify|a2b_hex|hex2bin)"
    r"|(?P<buffer>Buffer\.from))"
    r"""[ \t]*\([ \t]*b?(?P<quote>['"])(?P<data>[A-Za-z0-9+/=\s]*)(?P=quote)[ \t]*"""
    r"""(?:,[ \t]*['"](?P<form>base64|hex)['"][ \t]*)?\)"""
)


def _base64(data: bytes) -> bytes:
    return base64.b64decode(b"".join(data.split()), validate=True)


def _base32(data: bytes) -> bytes:
    return base64.b32decode(b"".join(data.split()))


def _hex(data: bytes) -> bytes:
    return bytes.fromhex(data.decode("ascii"))


def _unpacked(data: bytes) -> bytes | None:
    reader = zlib.decompressobj(31)
    text = reader.decompress(data, _MOST_UNPACKED)
    return text if reader.eof and not reader.unused_data else None


def _decoder(argv: tuple[str, ...]) -> Callable[[bytes], bytes | None] | None:
    """What ``argv`` does to the text it is given, when that is certain."""
    program = _program(argv[0])
    given = {word for word in argv[1:] if not isinstance(word, _HereString)}
    if program in {"base64", "base32"}:
        if not given <= _BASE64_FLAGS or given <= {"-", "-i", "--ignore-garbage"}:
            return None
        return _base64 if program == "base64" else _base32
    if program == "openssl":
        encoded = {"base64", "-base64", "-a"} & given
        return _base64 if given <= _OPENSSL_FLAGS and "-d" in given and encoded else None
    if program == "xxd":
        return _hex if given <= _XXD_FLAGS and "-r" in given and len(given - {"-"}) > 1 else None
    if program in {"gunzip", "zcat", "gzip"}:
        unpacks = program != "gzip" or given & {"-d", "-dc", "-cd", "--decompress"}
        return _unpacked if given <= _GZIP_FLAGS and unpacks else None
    if program == "rev" and not given:
        return lambda data: b"\n".join(line[::-1] for line in data.split(b"\n"))
    if program == "cat" and given <= {"-"}:
        return lambda data: data
    return None


def decoded(
    text: str | None, stages: list[tuple[str, ...]], pay: Callable[[int], bool]
) -> str | None:
    """What a pipe of decoders prints when it is given ``text``, or ``None``."""
    data = None if text is None else text.encode("utf-8", "replace")
    for argv in stages:
        decode = _decoder(argv)
        here = [word for word in argv[1:] if isinstance(word, _HereString)]
        if here:
            data = here[-1].encode("utf-8", "replace")
        if decode is None or data is None or not pay(len(data)):
            return None
        try:
            data = decode(data)
        except (ValueError, zlib.error):
            return None
    return _plain(data)


def _plain(data: bytes | None) -> str | None:
    if data is None:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if _NOT_TEXT.search(text) else text


def encoded_command(word: str) -> str | None:
    """The script in the argument of PowerShell's ``-EncodedCommand``."""
    try:
        text = base64.b64decode(word, validate=True).decode("utf-16-le")
    except ValueError:
        return None
    return None if _NOT_TEXT.search(text) else text


def read_literals(code: str) -> tuple[str, list[str]]:
    """Program text with each string it decodes itself written out, and those strings."""
    texts: list[str] = []
    out: list[str] = []
    done = 0
    for match in _CALL.finditer(code):
        form = match["form"]
        if match["buffer"] and form is None:
            continue
        read = _hex if match["hex"] or form == "hex" else _base32 if match["b32"] else _base64
        try:
            text = _plain(read(match["data"].encode("ascii")))
        except ValueError:
            continue
        if text is None:
            continue
        begin = match.start()
        while begin > done and (code[begin - 1].isalnum() or code[begin - 1] in "_$.:"):
            begin -= 1
        out += [code[done:begin], repr(text)]
        done = match.end()
        texts.append(text)
    return "".join((*out, code[done:])), texts
