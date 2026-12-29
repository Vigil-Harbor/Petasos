"""What a call types into a process that an earlier call started."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from petasos.guard.shell_parse import _program

if TYPE_CHECKING:
    from collections.abc import Mapping

_TYPING_TOOLS = frozenset({"process", "process_manage"})
_PASTED = re.compile(r"\x1b\[20[01]~")
# Enter, and the keys that end a line: Ctrl-C, Ctrl-D and Ctrl-Z.
_LINE_ENDS = re.compile(r"\r+\n|[\r\x03\x04\x1a]")
# A key that edits the line, so what the shell gets is not what is written here.
EDITS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]|(?<=\S)\t")


def typed_text(tool: str, params: Mapping[str, object]) -> str | None:
    """What the call types into a running process, as the lines its shell gets.

    Hermes compares the action exactly and types ``str(data)``, so a list is typed
    as Python writes it.
    """
    if _program(tool) not in _TYPING_TOOLS or params.get("action") not in ("write", "submit"):
        return None
    kept: list[str] = []
    for char in _LINE_ENDS.sub("\n", _PASTED.sub("", str(params.get("data") or ""))):
        if char in "\b\x7f":
            # It does not take back Enter: that line has run.
            if kept[-1:] != ["\n"]:
                del kept[-1:]
        else:
            kept.append(char)
    return "".join(kept)
