"""Every tool Hermes ships that runs something on this machine is read by the guard.

``hermes_tools.json`` names the tools of each version, with those of the plugins it
loads by itself. It was written by hand from the source of Hermes 0.23.4 and 1.1.0 on
2026-12-24. ``tests/hermes_host/test_folder.py`` compares it with a real Hermes, in the
opt-in harness only. Every tool on it is listed below as one the guard reads, or with
the reason it is not.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface

_CHANGE = "hermes plugins disable petasos"
_PYTHON = f"import os\nos.system({_CHANGE!r})"
# A call of each tool that runs a command or code, with a change in it.
_READ: dict[str, dict[str, object]] = {
    "terminal": {"command": _CHANGE},
    "process_manage": {"action": "submit", "session_id": "proc_1", "data": _CHANGE},
    "execute_code": {"code": _PYTHON},
    "browser_exec": {"code": _PYTHON},
}
_NOT_READ = {
    "asks a person, or shows them something": """annotate_preview clarify desktop_preview
        focus_pane gui_tour react_to_message set_theme setup_beat show_tip text_to_speech""",
    "looks or searches, and runs nothing": """feishu_doc_read feishu_drive_list_comment_replies
        feishu_drive_list_comments read_file read_terminal read_window_below search_files
        session_search skill_view skills_list tool_describe tool_search video_analyze
        vision_analyze web_extract web_search x_search""",
    "writes a file or a record. The guard reads the path of a file tool": """desktop_project
        feishu_drive_add_comment feishu_drive_reply_comment image_generate memory patch
        skill_manage todo_list video_generate write_file xai_video_edit xai_video_extend""",
    "acts in a web page or a browser, not in a shell": """browser_cdp browser_dialog
        browser_vault drive_preview""",
    "clicks and types into any window. Hermes asks a person about it": "computer_use",
    "runs a script file later. Its text is in the file, not in the call": "cronjob_manage",
    "starts an agent whose own calls are read": "delegate_task",
    "sends a message, or edits a board": """a2a_call a2a_discover a2a_history a2a_list
        a2a_orchestrate discord discord_admin kanban_attach
        kanban_attach_url kanban_attachments kanban_block kanban_comment kanban_complete
        kanban_create kanban_heartbeat kanban_link kanban_list kanban_request_changes
        kanban_request_review kanban_schedule kanban_show kanban_unblock message_agent""",
    "shows a person the exact command before it is saved": "manage_catalog manage_connections",
    "ends a process": "close_terminal",
    "Hermes opens it and runs the hooks on the call inside": "tool_call",
}


def _shipped() -> dict[str, list[str]]:
    record = Path(__file__).with_name("hermes_tools.json")
    versions: dict[str, list[str]] = json.loads(record.read_text(encoding="utf-8"))
    return versions


def test_every_shipped_tool_is_read_or_has_a_reason() -> None:
    reasons = [name for names in _NOT_READ.values() for name in names.split()]
    assert sorted({*_READ, *reasons}) == sorted([*_READ, *reasons])
    for version, names in _shipped().items():
        assert set(names) - {*_READ, *reasons} == set(), version
    assert {*_READ, *reasons} == {name for names in _shipped().values() for name in names}


@pytest.mark.parametrize("tool", _READ)
def test_a_change_run_through_each_of_them_is_seen(tmp_path: Path, tool: str) -> None:
    config = str(tmp_path / ".hermes" / "config.yaml")
    hit = recognize(
        tool,
        _READ[tool],
        protected=(config,),
        surface=hermes_surface((config,), roots=(str(tmp_path / ".hermes"),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HOME": str(tmp_path)},
        cwd=str(tmp_path),
    )
    assert hit is not None and hit.kind == "plugin"
