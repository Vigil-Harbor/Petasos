"""What the host says about a command, within the time of the call."""

from __future__ import annotations

import threading
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, TypeVar

from petasos.enforce.types import CommandJudge

if TYPE_CHECKING:
    from collections.abc import Callable

    from petasos.enforce.core import Core
    from petasos.enforce.messages import TimedOut
    from petasos.enforce.types import HostInfo

_T = TypeVar("_T")


class HostLate(TimeoutError):
    """The host did not answer about a command in time. ``late`` says why."""

    def __init__(self, late: TimedOut) -> None:
        super().__init__(late)
        self.late: TimedOut = late


def timed_host(core: Core, until: float) -> HostInfo:
    """The host, whose answers about a command come by ``until`` or raise ``HostLate``.

    They are asked for on the thread that reads commands, with the caller's context,
    so a host that never answers does not hold the caller.
    """
    host = core.host
    return replace(
        host,
        command_judge=partial(_ask, core, until, host.command_judge, CommandJudge.NOBODY),
        approval_policy_command=partial(_ask, core, until, host.approval_policy_command, False),
    )


def _ask(core: Core, until: float, question: Callable[[str], _T], unknown: _T, command: str) -> _T:
    began = threading.Event()

    async def ask() -> _T:
        try:
            return question(command)
        except Exception:
            return unknown

    try:
        return core.runtime.run_reading(ask, until, began)
    except TimeoutError:
        raise HostLate("out_of_time" if began.is_set() else "busy") from None
