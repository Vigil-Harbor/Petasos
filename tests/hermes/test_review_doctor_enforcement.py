"""Doctor's claims are checked against a real enforcer in a throwaway home."""

from __future__ import annotations

from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from petasos.config.layers import resolve
from petasos.config.secrets import Secrets
from petasos.enforce import Allow, Approve, Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.types import ApprovalGrant
from petasos.hermes.doctor import examine, render_text
from petasos.hermes.doctor_advice import approval_check, scanner_report
from petasos.hermes.settings import HermesSettings
from tests.hermes.conftest import enabled_config, healthy_home, write_config
from tests.hermes.test_review_effective_settings import _Store

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("flag", [None, "mode_off", "yolo", "context"])
@pytest.mark.parametrize("degraded", [False, True])
def test_no_human_approval_blocks_dangerous_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str | None, degraded: bool
) -> None:
    healthy_home(tmp_path, monkeypatch)
    resolved = resolve(
        {
            "role": "coding",
            "overrides": {"scanners": {"prompt_guard": {"enabled": "on" if degraded else "off"}}},
        }
    )
    if degraded:
        _, _, rows = scanner_report(resolved)
        if next(row for row in rows if row["id"] == "prompt_guard")["state"] != "unavailable":
            pytest.skip("Required scanner is available")
    grant = ApprovalGrant(**({flag: True} if flag is not None else {}))
    monkeypatch.setattr("petasos.hermes.host.approval_grant", lambda: grant)
    check = approval_check(resolved, hermes_available=True)
    snapshot = SettingsSnapshot(armed=True, config=resolved.config, secrets=Secrets(), token=1)
    with closing(
        Enforcer(
            lambda: snapshot,
            host=HostInfo(approve_directive=True, approval_grant=lambda: grant),
            spool_path=str(tmp_path / "events.jsonl"),
        )
    ) as enforcer:
        enforcer.start()
        assert enforcer.settle(20)
        decision = enforcer.tool_call(
            ToolCall(
                tool="terminal", args={"command": "ls" if degraded else "rm -rf /"}, session="s"
            )
        )
        assert isinstance(decision, Approve if flag is None else Block)
    if flag is not None:
        assert "blocks" in check.summary
        assert "Hermes would allow" not in check.summary


def test_paused_required_scanner_does_not_hold_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    healthy_home(tmp_path, monkeypatch)
    resolved = resolve(
        {"enabled": False, "overrides": {"scanners": {"prompt_guard": {"enabled": "on"}}}}
    )
    checks, suggestions, rows = scanner_report(resolved)
    row = next(r for r in rows if r["id"] == "prompt_guard")
    if row["state"] != "unavailable":
        pytest.skip("Required scanner is available")
    snapshot = SettingsSnapshot(armed=False, config=resolved.config, secrets=Secrets(), token=1)
    with closing(
        Enforcer(lambda: snapshot, spool_path=str(tmp_path / "events.jsonl"))
    ) as enforcer:
        enforcer.start()
        assert enforcer.settle(20)
        decision = enforcer.tool_call(
            ToolCall(
                tool="write_file", args={"path": "notes.txt", "content": "hello"}, session="s"
            )
        )
        assert isinstance(decision, Allow)
    assert row["consequence"] is None
    check = next(c for c in checks if c.id == "scanner_prompt_guard")
    assert "a person is asked" not in check.meaning
    assert "paused" in check.meaning
    assert not any("built-in checks still run" in suggestion for suggestion in suggestions)
    approval = approval_check(resolved, hermes_available=True)
    assert "paused" in approval.summary
    assert "handed to Hermes" not in approval.summary


def test_rejected_settings_cold_start_uses_armed_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(role="nope").replace("enabled: true", "enabled: false"))
    source = HermesSettings(_Store({"enabled": False, "role": "nope"}))
    with closing(
        Enforcer(
            source,
            host=HostInfo(approve_directive=True),
            registry=(),
            spool_path=str(home / "events.jsonl"),
        )
    ) as enforcer:
        enforcer.start()
        assert enforcer.settle(20)
        assert enforcer.status().armed
        decision = enforcer.tool_call(
            ToolCall(tool="terminal", args={"command": "rm -rf /"}, session="s")
        )
        assert isinstance(decision, Block)
    report = examine(home, home_reason="test")
    check = next(c for c in report.checks if c.id == "settings")
    assert "built-in defaults" in check.summary
    assert "armed" in check.summary


def test_redirected_pin_failure_does_not_claim_checks_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.hermes.doctor_support import read_config
    from petasos.hermes.managed import Managed

    home = healthy_home(tmp_path, monkeypatch)
    document, _ = read_config(home / "config.yaml")
    machine = tmp_path / "machine"
    other = tmp_path / "other"
    scope = Managed(
        directory=other,
        machine=machine,
        document={},
        machine_document={"plugins": {"enabled": ["petasos"]}},
        keys=frozenset(),
        in_force=True,
    )
    monkeypatch.setattr("petasos.hermes.doctor_pin.read_managed", lambda: scope)
    monkeypatch.setattr("petasos.hermes.doctor_pin.effective_config", lambda: document)
    source = HermesSettings(_Store({"enabled": True}))
    with closing(
        Enforcer(
            source,
            host=HostInfo(approve_directive=True),
            registry=(),
            spool_path=str(home / "events.jsonl"),
        )
    ) as enforcer:
        enforcer.start()
        assert enforcer.settle(20)
        assert enforcer.status().armed
        decision = enforcer.tool_call(
            ToolCall(tool="terminal", args={"command": "rm -rf /"}, session="s")
        )
        assert isinstance(decision, Approve)
    report = examine(home, home_reason="test")
    assert report.exit_code == 2
    output = render_text(report, verbose=False, color=False)
    assert "not checking tool calls" not in output
    assert output.count(report.paths_summary) == 1
