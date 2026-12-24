"""Questions Petasos asked the host to put to a person, until one says yes.

Another plugin may ask about the same call. The host then shows only one of
the questions, and nobody sees Petasos's own. A host that can stop a call after
its questions calls :func:`before_run` last, and a guardrail change or an upload
with no yes to Petasos's own question is refused there.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from petasos.enforce.decisions import Approve, Block, Decision
from petasos.enforce.guardrail import covered_since, needs_own_yes, not_asked_message

if TYPE_CHECKING:
    from petasos.enforce.core import Core
    from petasos.enforce.types import ApprovalNotice, ToolCall

_MAX_CALLS = 1024
_YES = frozenset({"once", "session", "always"})
_Call = tuple[str, str, str]


@dataclass
class _Ask:
    rule_key: str
    # The last question the host showed instead, and its answer.
    shown: str = ""
    answer: str = ""


class Asks:
    """Open questions by the host's ids for the call. A yes to one closes it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Inside a call by its arguments: two calls can carry one id, or none.
        self._open: OrderedDict[_Call, dict[str, _Ask]] = OrderedDict()

    def note(self, call: ToolCall, decision: Decision) -> None:
        """Remember ``decision`` when it is a question."""
        if not isinstance(decision, Approve) or not decision.rule_key:
            return
        with self._lock:
            self._open.setdefault(_ids(call), {})[_digest(call)] = _Ask(decision.rule_key)
            while len(self._open) > _MAX_CALLS:
                self._open.popitem(last=False)

    def heard(self, notice: ApprovalNotice) -> None:
        """Take in a question the host shows, or its answer."""
        call = (notice.session_id, notice.turn_id, notice.tool_call_id)
        with self._lock:
            asks = self._open.get(call, {})
            for digest, ask in list(asks.items()):
                if notice.pattern_key.removeprefix("plugin_rule:") != ask.rule_key:
                    ask.shown = notice.description or notice.pattern_key
                    ask.answer = notice.choice or ""
                elif notice.choice in _YES and notice.decided_by in {None, "human"}:
                    del asks[digest]

    def unanswered(self, call: ToolCall) -> list[_Ask]:
        """The questions about ``call`` that nobody said yes to.

        The host may have changed the arguments since, so they count only for a
        call without an id of its own.
        """
        ids = _ids(call)
        with self._lock:
            asks = self._open.get(ids, {})
            if ids[2]:
                return list(asks.values())
            found = asks.get(_digest(call))
            return [] if found is None else [found]


def before_run(core: Core, call: ToolCall) -> Block | None:
    """Record each question nobody said yes to, and refuse a call that needed that yes."""
    if not core.armed:
        return None
    refusal = None
    for ask in core.asks.unanswered(call):
        if covered_since(core, ask.rule_key):
            continue
        refused = needs_own_yes(ask.rule_key)
        if refused:
            refusal = Block(not_asked_message(call.tool))
        shown = f"Shown instead: {ask.shown}" if ask.shown else "No question was shown"
        core.emit(
            session_id=core.book.session_id(call.session, call.agent),
            tool=call.tool,
            event_type="not_asked",
            rule_id=ask.rule_key,
            reason=f"Answer: {ask.answer or 'none'}. {shown}",
            refused=refused,
            tool_call_id=call.tool_call_id,
            turn_id=call.turn_id,
        )
    return refusal


def _ids(call: ToolCall) -> _Call:
    return call.host_session or "", call.turn_id or "", call.tool_call_id or ""


def _digest(call: ToolCall) -> str:
    text = json.dumps([call.tool, dict(call.args)], sort_keys=True, default=repr)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
