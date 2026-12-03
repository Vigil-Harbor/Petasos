"""Missing-scanner advice follows real attended and unattended enforcement."""

from __future__ import annotations

from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from petasos.config.layers import resolve
from petasos.config.secrets import Secrets
from petasos.enforce import Allow, Approve, Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.types import ApprovalGrant
from petasos.hermes.doctor_advice import scanner_report
from tests.hermes.test_review_install_support import isolated_home as isolated_home

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.model import Scanner


@pytest.mark.parametrize("flag", [None, "mode_off", "yolo", "context"])
@pytest.mark.parametrize("fail_mode", ["open", "degraded", "closed"])
@pytest.mark.parametrize("posture", ["approve", "block"])
def test_missing_scanner_consequence_matches_host_approval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str | None,
    fail_mode: str,
    posture: str,
) -> None:
    grant = ApprovalGrant(**({flag: True} if flag else {}))
    monkeypatch.setattr("petasos.hermes.host.approval_grant", lambda: grant)
    resolved = resolve(
        {
            "overrides": {
                "fail_mode": fail_mode,
                "tools": {"dangerous_posture": posture},
                "scanners": {"prompt_guard": {"enabled": "on"}},
            }
        }
    )
    checks, _, rows = scanner_report(resolved)
    row = next(row for row in rows if row["id"] == "prompt_guard")
    if row["state"] != "unavailable":
        pytest.skip("Required scanner is available")
    consequence = row["consequence"]
    assert isinstance(consequence, dict)
    check = next(check for check in checks if check.id == "scanner_prompt_guard")
    snapshot = SettingsSnapshot(armed=True, config=resolved.config, secrets=Secrets(), token=1)
    expected = (
        Allow if fail_mode == "open" else Approve if posture == "approve" and not flag else Block
    )
    with closing(
        Enforcer(
            lambda: snapshot,
            host=HostInfo(approve_directive=True, approval_grant=lambda: grant),
            spool_path=str(tmp_path / "events.jsonl"),
        )
    ) as enforcer:
        enforcer.start()
        assert enforcer.settle(20)
        for tool in ("write_file", "terminal", "read_file", "web_search"):
            decision = enforcer.tool_call(
                ToolCall(
                    tool=tool,
                    args={"path": "notes.txt", "content": "hello", "command": "ls"},
                    session=f"s-{tool}",
                )
            )
            assert isinstance(decision, Allow if tool in {"read_file", "web_search"} else expected)
    if expected is Approve:
        assert "wait for a person" in consequence["title"]
        assert "a person is asked" in check.meaning
    elif expected is Block:
        assert "are blocked" in consequence["title"]
        assert "blocked" in check.meaning
        assert "a person is asked" not in check.meaning
    else:
        assert consequence["holds"] is False
        assert "still run without it" in check.meaning


@pytest.mark.parametrize(
    ("posture", "words"),
    [("approve", "a person is asked"), ("block", "are blocked")],
)
def test_installed_but_unusable_required_scanner_states_what_happens_to_calls(
    monkeypatch: pytest.MonkeyPatch, posture: str, words: str
) -> None:
    """Whatever stops a required scanner, calls are held the same way, and the row says so."""
    from dataclasses import replace

    from petasos.scanners.registry import REGISTRY, BuildContext

    def unusable(_section: object, _context: BuildContext) -> Scanner:
        raise RuntimeError("The model is not downloaded")

    registry = tuple(
        replace(spec, build=unusable) if spec.id == "prompt_guard" else spec for spec in REGISTRY
    )
    resolved = resolve(
        {
            "overrides": {
                "tools": {"dangerous_posture": posture},
                "scanners": {"prompt_guard": {"enabled": "on"}},
            }
        }
    )
    # A person is attached, whatever this machine's own approval state is.
    monkeypatch.setattr("petasos.hermes.host.approval_grant", lambda: ApprovalGrant())
    checks, _, rows = scanner_report(resolved, registry=registry)
    row = next(row for row in rows if row["id"] == "prompt_guard")
    check = next(check for check in checks if check.id == "scanner_prompt_guard")
    assert row["state"] == "unavailable"
    assert check.meaning.startswith("The model is not downloaded.")
    assert words in check.meaning
