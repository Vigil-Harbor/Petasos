"""Which tools count as sending, and what the outgoing rule does with them."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.decisions import is_egress_sink, sending_tools
from petasos.model import Position, ScanFinding, ScanResult, Severity

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_DEFAULT = PetasosConfig()
_LIST_ONLY = replace(_DEFAULT, egress=replace(_DEFAULT.egress, recognise_tools=False))
_EMPTY = replace(_DEFAULT, egress=replace(_DEFAULT.egress, sink_tools=()))
_DETAIL = "Jane Example, 12 Made Up Road"
_SLACK = "mcp__slack__slack_post_message"


@pytest.mark.parametrize(
    "tool",
    [
        "send_email",
        "clipboard_write",
        "GmailSendEmail",
        "gmail-send-email",
        _SLACK,
        "mcp__github__push_files",
        "add_issue_comment",
    ],
)
def test_a_name_that_says_it_sends_is_a_sending_tool(tool: str) -> None:
    assert is_egress_sink(tool, sending_tools(_DEFAULT.egress))


@pytest.mark.parametrize(
    "tool",
    [
        "gmail_get_message",
        "GmailReadEmail",
        "mcp__send__read_page",  # the server's name does not count
        "delete_message",
        "write_file",
        "terminal",
        "browser_navigate",
        "web_search",
        "postpone_event",
        "",
    ],
)
def test_other_names_are_not_sending_tools(tool: str) -> None:
    assert not is_egress_sink(tool, sending_tools(_DEFAULT.egress))


def test_the_operator_and_the_host_add_names() -> None:
    own = replace(_DEFAULT.egress, sink_tools=("Create_Issue",))
    tools = sending_tools(own, {"discord"})
    assert is_egress_sink("mcp__github__create_issue", tools)
    assert is_egress_sink("discord", tools)
    assert is_egress_sink("send_email", tools)


def test_with_recognition_off_only_the_list_counts() -> None:
    tools = sending_tools(_LIST_ONLY.egress, {"discord"})
    assert is_egress_sink("send_email", tools)
    assert not is_egress_sink("slack_post_message", tools)
    assert not is_egress_sink("discord", tools)


def test_an_empty_list_turns_the_rule_off() -> None:
    tools = sending_tools(_EMPTY.egress, {"discord"})
    assert not any(is_egress_sink(name, tools) for name in ("send_email", "discord", _SLACK))


class _Details:
    name = "details"

    async def scan(self, text: str, **_options: object) -> ScanResult:
        at = text.find(_DETAIL)
        found = ScanFinding(
            rule_id="details.address",
            finding_type="pii",
            severity=Severity.HIGH,
            confidence=0.9,
            message="A postal address",
            scanner_name=self.name,
            position=Position(max(at, 0), max(at, 0) + len(_DETAIL)),
        )
        return ScanResult(self.name, (found,) if at >= 0 else ())


@pytest.fixture
def start() -> Iterator[Callable[[list[SettingsSnapshot]], Enforcer]]:
    built: list[Enforcer] = []

    def build(settings: list[SettingsSnapshot]) -> Enforcer:
        enforcer = Enforcer(
            lambda: settings[-1],
            host=HostInfo(sending_tools=frozenset({"discord"})),
            scanners=(_Details(),),
        )
        built.append(enforcer)
        enforcer.start()
        assert enforcer.settle(10)
        return enforcer

    yield build
    for enforcer in built:
        enforcer.close()


def _snapshot(config: PetasosConfig, token: int) -> SettingsSnapshot:
    return SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=token)


def _stopped(enforcer: Enforcer, tool: str, text: str = _DETAIL) -> bool:
    return isinstance(enforcer.tool_call(ToolCall(tool, {"text": text}, session="s")), Block)


def test_personal_details_are_stopped_and_other_text_is_not(
    start: Callable[[list[SettingsSnapshot]], Enforcer],
) -> None:
    enforcer = start([_snapshot(_DEFAULT, 1)])
    for tool in (_SLACK, "discord", "send_email"):
        assert _stopped(enforcer, tool)
        assert not _stopped(enforcer, tool, "Lunch is at noon.")
    assert not _stopped(enforcer, "write_file")


def test_the_setting_changes_a_running_session_both_ways(
    start: Callable[[list[SettingsSnapshot]], Enforcer],
) -> None:
    settings = [_snapshot(_LIST_ONLY, 1)]
    enforcer = start(settings)
    assert not _stopped(enforcer, _SLACK)
    assert not _stopped(enforcer, "discord")
    assert _stopped(enforcer, "send_email")
    settings.append(_snapshot(_DEFAULT, 2))
    enforcer.refresh()
    assert _stopped(enforcer, _SLACK)
    assert _stopped(enforcer, "discord")
