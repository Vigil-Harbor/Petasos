"""A resolved host folder with literal syntax characters keeps guardrail approval."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Approve, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("name", ["cash$box", "cash`box", "cash$(box)", "cash%box%"])
def test_a_literal_folder_keeps_the_enforcers_plugin_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    home = tmp_path / name / ".hermes"
    plugin = home / "plugins" / "petasos"
    plugin.mkdir(parents=True)
    (plugin / "plugin.yaml").write_text("name: petasos\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    config = PetasosConfig()
    config = replace(
        config,
        scanners=replace(
            config.scanners, prompt_guard=replace(config.scanners.prompt_guard, enabled="off")
        ),
    )
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    surface = hermes_surface((str(plugin),), roots=(str(home),))
    enforcer = Enforcer(
        lambda: snapshot,
        host=HostInfo(
            approve_directive=True,
            protected_paths=lambda: frozenset({str(plugin)}),
            guardrail_surface=lambda: surface,
            redactor=lambda text, **_kwargs: text,
        ),
        spool_path=str(tmp_path / "events.jsonl"),
    )
    enforcer.start()
    try:
        assert enforcer.settle(10)
        decision = enforcer.tool_call(
            ToolCall(
                "terminal",
                {"command": 'env -C "$HERMES_HOME/plugins/petasos" rm plugin.yaml'},
                session="s",
                folder=str(tmp_path / "work"),
            )
        )
        assert isinstance(decision, Approve), decision
        assert "plugin.yaml" in decision.message
    finally:
        enforcer.close()
