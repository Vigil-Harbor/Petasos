"""Which tools count as sending, and what the outgoing rule does with them."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.sending import sending_tools
from petasos.model import Position, ScanFinding, ScanResult, Severity

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

_DEFAULT = PetasosConfig()
_LIST_ONLY = replace(_DEFAULT, egress=replace(_DEFAULT.egress, recognise_tools=False))
_EMPTY = replace(_DEFAULT, egress=replace(_DEFAULT.egress, sink_tools=()))
# What Hermes makes of slack_post_message on a server with a long name.
_CUT = "mcp__north_america_customer_support_workspace_productio_05136778"
_DETAIL = "Jane Example, 12 Made Up Road"
_SLACK = "mcp__slack__slack_post_message"


def _host(tool: str, _args: Mapping[str, object]) -> bool:
    return tool == "discord"


@pytest.mark.parametrize(
    "tool",
    [
        "send_email",
        "clipboard_write",
        "GmailSendEmail",
        "gmail-send-email",
        _SLACK,
        "mcp__github__push_files",
        # Outlook's name for it.
        "forward_email",
        "mcp__outlook__forwardEmail",
        # Nothing but the thing that is sent.
        "email",
        "mcp__phone__sms",
        "mcp__phone__sms_message",
        # The server is registered as ``office__search``.
        "mcp__office__search__sendEmail",
        "mcp__office__delete__post_message_",
    ],
)
def test_a_name_that_says_it_sends_is_a_sending_tool(tool: str) -> None:
    assert sending_tools(_DEFAULT.egress).covers(tool, {})


@pytest.mark.parametrize(
    "tool",
    [
        "gmail_get_message",
        "GmailReadEmail",
        # The server's name does not count, whatever it holds.
        "mcp__send__read_page",
        "mcp__mail__open_page",
        "mcp__office__mail__searchEmails",
        "mcp__office__send__open_page",
        # The other word may be a verb that sends nothing.
        "mcp__emailens__analyze_email",
        "create_tweet",
        "email_preview",
        # The thing comes first, and the verb still decides.
        "email_search",
        "mark_message_read",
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
    assert not sending_tools(_DEFAULT.egress).covers(tool, {})


def test_the_operator_and_the_host_add_names() -> None:
    own = replace(_DEFAULT.egress, sink_tools=("Create_Issue",))
    tools = sending_tools(own, _host)
    assert tools.covers("mcp__github__create_issue", {})
    assert tools.covers("discord", {})
    assert tools.covers("send_email", {})


@pytest.mark.parametrize(
    ("listed", "tool", "covered"),
    [
        ("http_request", "http_request", True),
        ("http_request", "mcp__office__http_request", True),
        # Renaming the server does not take its tool off the list.
        ("http_request", "mcp__office__search__http_request", True),
        ("http_request", "mcp__office__search__HttpRequest", True),
        # The name as Hermes shows it keeps working.
        ("mcp__office__search__http_request", "mcp__office__search__http_request", True),
        ("mcp__office__http_request", "mcp__office__http_request", True),
        ("MCP__Office__HttpRequest", "mcp__office__http_request", True),
        # A whole name means one tool on one server.
        ("mcp__office__http_request", "mcp__local__http_request", False),
        ("mcp__office__http_request", "http_request", False),
        ("mcp__office__http_request", "mcp__office__search__http_request", False),
        (
            "mcp__office__preview__http_request",
            "mcp__local__sandbox__preview__http_request",
            False,
        ),
        # A server that has the name of a listed tool does not list its tools.
        ("http_request", "mcp__http_request__read_page", False),
        ("http_request", "mcp__office__http_request__read_page", False),
        ("http_request", "office__http_request", False),
        ("http_request", "mcp__office__", False),
        # Nothing in the name says where the server's part ends, so this one counts too.
        ("http_request", "mcp__office__preview__http_request", True),
        # A listed name that holds ``__`` itself is found behind any server's name.
        ("preview__http_request", "mcp__office__search__preview__http_request", True),
        ("preview__http_request", "mcp__office__search__http_request", False),
        # So it also covers ``http_request`` on a server named ``office__preview``.
        ("preview__http_request", "mcp__office__preview__http_request", True),
        ("preview__http_request", "mcp__office__my_preview__http_request", False),
        # A shortened name is found as Hermes shows it, never by the tool's own name.
        ("http_request", _CUT, False),
        (_CUT, _CUT, True),
    ],
)
def test_the_list_names_the_tool_and_not_its_server(listed: str, tool: str, covered: bool) -> None:
    own = replace(_LIST_ONLY.egress, sink_tools=(listed,))
    assert sending_tools(own).covers(tool, {}) is covered


def test_with_recognition_off_only_the_list_counts() -> None:
    tools = sending_tools(_LIST_ONLY.egress, _host)
    assert tools.covers("send_email", {})
    assert not tools.covers("slack_post_message", {})
    assert not tools.covers("discord", {})


def test_an_empty_list_turns_the_rule_off() -> None:
    tools = sending_tools(_EMPTY.egress, _host)
    assert not any(tools.covers(name, {}) for name in ("send_email", "discord", _SLACK))


def test_a_name_the_host_cut_short_counts_as_sending() -> None:
    assert len(_CUT) == 64
    assert sending_tools(_DEFAULT.egress).covers(_CUT, {})
    assert not sending_tools(_LIST_ONLY.egress).covers(_CUT, {})
    # A name that only looks alike is judged as usual.
    assert not sending_tools(_DEFAULT.egress).covers("mcp__notes__open_05136778", {})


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
def events() -> list[Mapping[str, object]]:
    return []


@pytest.fixture
def start(
    events: list[Mapping[str, object]],
) -> Iterator[Callable[[list[SettingsSnapshot]], Enforcer]]:
    class Sink:
        def emit(self, event: Mapping[str, object]) -> bool:
            events.append(event)
            return True

    built: list[Enforcer] = []

    def build(settings: list[SettingsSnapshot]) -> Enforcer:
        enforcer = Enforcer(
            lambda: settings[-1],
            host=HostInfo(sends=_host, redactor=lambda text, **_options: text),
            scanners=(_Details(),),
            events=Sink(),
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


def test_a_shortened_name_is_said_in_the_message_and_the_record(
    start: Callable[[list[SettingsSnapshot]], Enforcer], events: list[Mapping[str, object]]
) -> None:
    enforcer = start([_snapshot(_DEFAULT, 1)])
    decision = enforcer.tool_call(ToolCall(_CUT, {"text": _DETAIL}, session="s"))
    assert isinstance(decision, Block)
    assert "name was shortened" in decision.message
    (row,) = [event for event in events if event["event_type"] == "quarantine"]
    assert str(row["reason"]).endswith("(the host shortened this tool's name)")
    assert not _stopped(enforcer, _CUT, "Lunch is at noon.")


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
