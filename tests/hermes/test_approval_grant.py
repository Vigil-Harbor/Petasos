"""Approval probes fail closed while ordinary human approvals remain usable."""

from __future__ import annotations

from contextvars import ContextVar
from types import SimpleNamespace
from typing import Any

import pytest

from petasos.hermes import host


def _raise() -> Any:
    raise RuntimeError("approval probe failed")


@pytest.mark.parametrize("probe", ["yolo", "mode", "config", "missing_yolo"])
def test_a_failing_approval_probe_reports_an_unattended_grant(
    monkeypatch: pytest.MonkeyPatch, probe: str
) -> None:
    approval = SimpleNamespace(_yolo_active=lambda: False)
    context = SimpleNamespace(_get_approval_mode=lambda: "manual")
    config = SimpleNamespace(load_config=lambda: {"approvals": {"mode": "manual"}})
    if probe == "yolo":
        approval._yolo_active = _raise
    elif probe == "mode":
        context._get_approval_mode = _raise
    elif probe == "config":
        config.load_config = _raise
    else:
        delattr(approval, "_yolo_active")
    monkeypatch.setattr(host, "_approval", lambda: approval)
    monkeypatch.setattr(host, "load_module", lambda _name: context)
    monkeypatch.setattr(host, "_config", lambda: config)
    grant = host.approval_grant()
    assert grant.yolo
    assert grant.unattended


def test_normal_and_always_approved_probes_are_still_honoured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approval = SimpleNamespace(
        _yolo_active=lambda: False,
        is_approved=lambda command, rule: rule == "plugin_rule:kept",
    )
    monkeypatch.setattr(host, "_approval", lambda: approval)
    monkeypatch.setattr(host, "_config", lambda: SimpleNamespace(load_config=lambda: {}))
    assert not host.approval_grant().unattended
    assert host.rule_always_approved("kept")
    assert not host.rule_always_approved("other")


@pytest.mark.parametrize(
    ("present", "modes", "approves", "nobody"),
    [
        (False, ["approve"], True, True),
        (False, ["deny"], False, True),
        (False, ["deny", "approve"], True, True),
        (False, [], False, False),
        (True, ["approve"], False, False),
    ],
)
def test_hermes_says_whether_this_turn_has_nobody_to_ask(
    monkeypatch: pytest.MonkeyPatch, present: bool, modes: list[str], approves: bool, nobody: bool
) -> None:
    contexts = [SimpleNamespace(mode=lambda mode=mode: mode) for mode in modes]
    approval = SimpleNamespace(
        _yolo_active=lambda: False,
        _presence=lambda: (None, False, present, False),
        _unattended_contexts=lambda: contexts,
    )
    monkeypatch.setenv("HERMES_CRON_SESSION", "1")
    monkeypatch.setattr(host, "_approval", lambda: approval)
    settings = {"approvals": {"mode": "manual", "cron_mode": "approve"}}
    monkeypatch.setattr(host, "_config", lambda: SimpleNamespace(load_config=lambda: settings))
    grant = host.approval_grant()
    assert (grant.context, grant.unattended, grant.nobody) == (approves, approves, nobody)


@pytest.mark.parametrize("missing", ["_presence", "_unattended_contexts"])
def test_a_failing_look_at_the_turn_counts_as_nobody_there(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    approval = SimpleNamespace(
        _yolo_active=lambda: False,
        _presence=lambda: (None, False, False, False),
        _unattended_contexts=lambda: [],
    )
    setattr(approval, missing, _raise)
    monkeypatch.setattr(host, "_approval", lambda: approval)
    monkeypatch.setattr(host, "_config", lambda: SimpleNamespace(load_config=lambda: {}))
    assert host.approval_grant().unattended


@pytest.mark.parametrize(
    ("claim", "marks", "loop"),
    [("token", {}, True), (None, {"loop_tick_id": ""}, True), (None, {"other": ""}, False)],
)
def test_a_loop_tick_in_a_chat_has_nobody_there(
    monkeypatch: pytest.MonkeyPatch, claim: str | None, marks: dict[str, str], loop: bool
) -> None:
    """Hermes says a person can answer in both kinds of turn."""
    turn: ContextVar[Any] = ContextVar("turn", default=None)
    modules = {
        "tools.approval": SimpleNamespace(
            _yolo_active=lambda: False,
            _presence=lambda: (None, False, True, False),
            _unattended_contexts=lambda: [],
        ),
        "gateway.session_context": SimpleNamespace(_SESSION_TURN_EVENT=turn),
        "gateway.run_loop_acceptance": SimpleNamespace(
            loop_tick_id=lambda event: event and event.claim, LOOP_TICK_METADATA="loop_tick_id"
        ),
    }
    monkeypatch.setattr(host, "load_module", modules.get)
    assert not host.approval_grant().nobody
    turn.set(SimpleNamespace(claim=claim, metadata=marks))
    grant = host.approval_grant()
    assert (grant.nobody, grant.unattended) == (loop, False)

    # A Hermes without the helper cannot say, so the turn stays an ordinary one.
    del modules["gateway.run_loop_acceptance"]
    assert not host.approval_grant().nobody
