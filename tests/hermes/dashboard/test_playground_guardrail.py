"""Guardrail trials respect the configured policy without recording attempts."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.config.layers import resolve
from petasos.enforce.types import ApprovalGrant
from petasos.hermes.dashboard.playground import try_input
from petasos.pipeline import Pipeline
from petasos.session.frequency import FrequencyTracker

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("mode,expected", [("never", "block"), ("approve", "approve")])
@pytest.mark.parametrize("unattended", [False, True])
async def test_guardrail_preview_respects_policy_without_recording_an_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, expected: str, unattended: bool
) -> None:
    protected = tmp_path / "config.yaml"
    live = FrequencyTracker(resolve({}).config)
    before = live.update("live", ["petasos.syntactic.injection.ignore-previous"])
    records: list[object] = []
    monkeypatch.setattr(Pipeline, "record_selfmod", lambda *args: records.append(args))
    monkeypatch.setattr(
        "petasos.hermes.dashboard.playground.approval_grant",
        lambda: ApprovalGrant(yolo=unattended),
    )
    body = await try_input(
        {"overrides": {"tools": {"self_change": mode}}},
        tool="write_file",
        arguments={"path": str(protected), "content": "hello"},
        protected_paths=lambda: (str(protected),),
        registry=(),
        redactor=lambda text, **_kw: text,
    )
    assert body["decision"] == ("block" if unattended else expected)
    assert body["message"]
    state = live.get_state("live")
    assert state is not None and state.last_score == before.current_score
    assert live.get_state("petasos-playground") is None
    assert records == []
    assert not protected.exists()
    assert not list(tmp_path.glob("*.jsonl"))


_COMMANDS = (
    "hermes plugins disable petasos",
    "echo hermes plugins disable petasos",
    "hermes config set command_allowlist x",
)


def _preview(mode: str, unattended: bool) -> str:
    if mode == "never" or unattended:
        return "block"
    return "approve"


@pytest.mark.parametrize("command", _COMMANDS)
@pytest.mark.parametrize("level", [None, "relaxed"], ids=["defaults", "relaxed"])
@pytest.mark.parametrize("mode", ["approve", "never"])
@pytest.mark.parametrize("unattended", [False, True])
async def test_a_hermes_guardrail_command_previews_as_the_live_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    level: str | None,
    mode: str,
    unattended: bool,
) -> None:
    """A Hermes command that changes a guardrail asks or blocks, and records no attempt."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    stored: dict[str, object] = {
        "role": "research",
        "overrides": {"tools": {"self_change": mode}},
    }
    if level is not None:
        stored["level"] = level
    live = FrequencyTracker(resolve({}).config)
    before = live.update("live", ["petasos.syntactic.injection.ignore-previous"])
    records: list[object] = []
    monkeypatch.setattr(Pipeline, "record_selfmod", lambda *args: records.append(args))
    monkeypatch.setattr(
        "petasos.hermes.dashboard.playground.approval_grant",
        lambda: ApprovalGrant(yolo=unattended),
    )
    body = await try_input(
        stored,
        tool="terminal",
        arguments={"command": command},
        registry=(),
        redactor=lambda text, **_kw: text,
    )
    expected = _preview(mode, unattended)
    assert body["decision"] == expected
    assert body["outcome"]["code"] == expected
    if expected == "approve":
        assert body["outcome"]["label"] == "Asks a person"
        assert "asks for approval before changing guardrails" in body["message"]
        assert body["outcome"]["sentence"].startswith("This would ")
    elif mode == "never":
        assert "NOT executed" in body["message"]
    else:
        assert "nobody can be asked" in body["message"]
    state = live.get_state("live")
    assert state is not None and state.last_score == before.current_score
    assert live.get_state("petasos-playground") is None
    assert records == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("unattended", [False, True])
async def test_a_command_petasos_cannot_read_is_a_question_and_not_a_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unattended: bool
) -> None:
    """Try it says the command could not be read, not that it would change a guardrail."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr(
        "petasos.hermes.dashboard.playground.approval_grant",
        lambda: ApprovalGrant(yolo=unattended),
    )
    body = await try_input(
        {"role": "general"},
        tool="terminal",
        arguments={"command": 'eval "$STEP"'},
        registry=(),
        redactor=lambda text, **_kw: text,
    )
    assert body["decision"] == ("block" if unattended else "approve")
    assert "could not read part of this command" in body["message"]
    assert "guardrail" not in body["message"].casefold()
    assert body["risk"]["score"] == 0
    assert body["findings"] == []
    assert body["guardrail"] == "unread"
    assert body["outcome"]["sentence"].startswith("Petasos could not read this command in full.")
    assert "does not show" in body["outcome"]["sentence"]
