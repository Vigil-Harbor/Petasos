"""``petasos stops`` lists the stopped conversations, and ``stops lift`` lets one go on."""

from __future__ import annotations

import argparse
import base64
import json
import os
import shlex
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from petasos.cli import main
from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.enforce import Approve, Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.events import verification_key, verify_event
from petasos.enforce.stops import LIFTED, add_stop, read_stops
from petasos.guard.guard import ToolCallGuard
from petasos.guard.guardrail import recognize
from petasos.guard.surface import path_kind
from petasos.hermes.commands import install_registered_cli, run_registered
from petasos.hermes.dashboard.words import describe_event
from petasos.hermes.home import EVENTS_NAME, STOPS_NAME, HermesConfigResolution
from petasos.hermes.plugin import guardrail_surface, host_info, protected_paths
from petasos.hermes.stops_cmd import _AGENT_MARKS, stops_check
from petasos.pipeline import Pipeline
from petasos.session.frequency import FrequencyTracker
from tests.hermes.conftest import healthy_home

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

_ID = "20261223_101500_ab12cd"
_OTHER = "20261223_111500_ef34ab"


def _stop(home: Path, *ids: str) -> None:
    for number, key in enumerate(ids):
        add_stop(str(home / STOPS_NAME), key, 1_700_000_000.0 + number)


def _stopped(home: Path) -> list[str]:
    return list(read_stops(str(home / STOPS_NAME)).stopped)


def _records(home: Path) -> list[dict[str, Any]]:
    path = home / EVENTS_NAME
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _registered(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="hermes petasos")
    install_registered_cli(parser)
    return int(run_registered(parser.parse_args(argv)) or 0)


@pytest.fixture(params=[main, _registered], ids=["petasos", "hermes petasos"])
def run(request: pytest.FixtureRequest) -> Callable[[list[str]], int]:
    found: Callable[[list[str]], int] = request.param
    return found


@pytest.fixture(autouse=True)
def _account(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("petasos.hermes.stops_cmd.getpass.getuser", lambda: "sam")
    for name in _AGENT_MARKS:
        monkeypatch.delenv(name, raising=False)


def test_the_list_says_when_and_where_and_never_what_was_said(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run: Callable[[list[str]], int],
) -> None:
    @contextmanager
    def rows(home: str, patience: float) -> Iterator[Callable[[str], Mapping[str, Any]]]:
        assert home == str(tmp_path)
        yield (
            lambda key: (
                {"source": "telegram", "started_at": 1_699_990_000.0, "title": "Tax letter"}
                if key == _ID
                else {}
            )
        )

    monkeypatch.setattr("petasos.hermes.stops_cmd.session_rows", rows)
    _stop(tmp_path, _ID, _OTHER)
    assert run(["stops", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    first, second = (line for line in out.splitlines() if line.startswith("  "))
    assert first.startswith(f"  {_OTHER}  stopped 2023-11-1")
    assert second.startswith(f"  {_ID}  stopped 2023-11-1")
    assert ", from telegram, begun 2023-11-1" in second
    assert "Tax letter" not in out
    how = out.splitlines()[-1]
    assert "stops lift" in how and str(tmp_path) in how and how.endswith(" <id>")


def test_the_list_works_when_hermes_cannot_say_more(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], run: Callable[[list[str]], int]
) -> None:
    assert run(["stops", "--home", str(tmp_path)]) == 0
    # In another profile than the one that was meant, the folder shows it.
    out = capsys.readouterr().out
    assert "No conversation is stopped in " in out and tmp_path.name in out
    _stop(tmp_path, "a\x1b[2Jb")
    with (tmp_path / STOPS_NAME).open("ab") as handle:
        handle.write(b"not a line\n")
    assert run(["stops", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "a?[2Jb  stopped" in out and "\x1b" not in out
    assert "could not be read, so a stop on one does not hold: 1" in out


@pytest.mark.parametrize("home_first", [True, False])
def test_a_lift_lets_one_go_on_and_records_who_and_when(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run: Callable[[list[str]], int],
    home_first: bool,
) -> None:
    secret = b"a test value that signs nothing real"
    monkeypatch.setattr(
        "petasos.hermes.stops_cmd.profile_secrets",
        lambda home: {"PETASOS_SESSION_SECRET": base64.b64encode(secret).decode()},
    )
    _stop(tmp_path, _ID, _OTHER)
    home = ["--home", str(tmp_path)]
    argv = ["stops", *home, "lift", _ID] if home_first else ["stops", "lift", _ID, *home]
    assert run(argv) == 0
    out = capsys.readouterr().out
    assert "can go on" in out and "starts at zero" in out
    assert _stopped(tmp_path) == [_OTHER]
    line = read_stops(str(tmp_path / STOPS_NAME)).last[_ID]
    assert (line.state, line.by) == (LIFTED, "sam")
    (record,) = _records(tmp_path)
    assert (record["event_type"], record["session_id"], record["by"]) == (
        "stop_lifted",
        _ID,
        "sam",
    )
    assert record["timestamp"] == pytest.approx(line.at, abs=60)
    assert verify_event(record, verification_key(secret))
    assert "sam lifted the stop" in describe_event(record)


def test_an_id_that_is_not_stopped_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], run: Callable[[list[str]], int]
) -> None:
    _stop(tmp_path, _OTHER)
    before = (tmp_path / STOPS_NAME).read_bytes()
    assert run(["stops", "lift", _ID, "--home", str(tmp_path)]) == 2
    assert f"No stopped conversation has the id {_ID}" in capsys.readouterr().out
    assert (tmp_path / STOPS_NAME).read_bytes() == before
    assert _records(tmp_path) == []


def test_a_list_that_cannot_be_read_is_said_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], run: Callable[[list[str]], int]
) -> None:
    (tmp_path / STOPS_NAME).mkdir()
    for argv in (["stops"], ["stops", "lift", _ID]):
        assert run([*argv, "--home", str(tmp_path)]) == 2
        assert "could not be" in capsys.readouterr().out


@pytest.mark.parametrize("mark", _AGENT_MARKS)
def test_a_lift_that_hermes_ran_for_an_agent_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run: Callable[[list[str]], int],
    mark: str,
) -> None:
    _stop(tmp_path, _ID)
    monkeypatch.setenv(mark, "anything")
    assert run(["stops", "lift", _ID, "--home", str(tmp_path)]) == 2
    out = capsys.readouterr().out
    assert "Not lifted." in out and "only a person lifts a stop" in out
    assert _stopped(tmp_path) == [_ID]
    assert _records(tmp_path) == []
    assert run(["stops", "--home", str(tmp_path)]) == 0


def test_the_message_of_a_stop_names_the_list_and_no_folder() -> None:
    assert host_info().stops_command == "hermes petasos stops"


def test_doctor_says_what_is_stopped_and_what_is_wrong(tmp_path: Path) -> None:
    assert stops_check(tmp_path) is None
    assert not (tmp_path / STOPS_NAME).exists()
    _stop(tmp_path, _ID, _OTHER)
    found = stops_check(tmp_path)
    assert found is not None and found.status == "info" and "2" in found.summary
    with (tmp_path / STOPS_NAME).open("ab") as handle:
        handle.write(b"not a line\n")
    found = stops_check(tmp_path)
    assert found is not None and found.status == "warn"
    assert "damaged" in found.summary and "not read: 1" in found.summary
    assert "does not hold" in found.meaning
    (tmp_path / STOPS_NAME).unlink()
    (tmp_path / STOPS_NAME).mkdir()
    found = stops_check(tmp_path)
    assert found is not None and found.status == "warn" and "cannot be used" in found.summary


def test_doctor_says_when_more_are_stopped_than_the_limit(tmp_path: Path) -> None:
    _stop(tmp_path, _ID, _OTHER)
    within, over = stops_check(tmp_path, 2), stops_check(tmp_path, 1)
    assert within is not None and not within.meaning
    assert over is not None and "All of them are kept" in over.meaning


def test_the_doctor_report_holds_the_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    _stop(home, _ID)
    line = "Conversations stopped until a person lifts the stop: 1."
    assert main(["doctor", "--home", str(home), "--verbose"]) == 0
    assert line in capsys.readouterr().out
    # The plain report says what is wrong and nothing else.
    assert main(["doctor", "--home", str(home)]) == 0
    assert line not in capsys.readouterr().out
    with (home / STOPS_NAME).open("ab") as handle:
        handle.write(b"not a line\n")
    main(["doctor", "--home", str(home)])
    assert "The list of stopped conversations is damaged." in capsys.readouterr().out


def test_both_lists_of_protected_files_hold_the_file_of_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "hermes"
    homes = [root, root / "profiles" / "work", root / "profiles" / "play"]
    for home in homes:
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(homes[1]))
    monkeypatch.setattr("petasos.hermes.home.hermes_root", lambda: root)
    config = PetasosConfig()
    guard = ToolCallGuard(Pipeline(config=config), FrequencyTracker(config), config)

    def resolved(paths: Any) -> set[str]:
        return {os.path.normcase(str(Path(path).resolve())) for path in paths}

    wanted = resolved(
        home / f"{STOPS_NAME}{suffix}" for home in homes for suffix in ("", ".lock", ".tmp")
    )
    assert wanted <= resolved(protected_paths())
    assert wanted <= resolved(guard.selfmod_target_paths())
    assert {path_kind(path) for path in wanted} == {"stops"}
    # A named profile may archive the root home's event record without a question.
    record = resolved([root / EVENTS_NAME, root / f"{EVENTS_NAME}.rot"])
    assert not record & resolved(protected_paths())


@pytest.mark.parametrize("supplied", [False, True])
@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("suffix", [".lock", ".tmp"])
@pytest.mark.parametrize("tool", ["write_file", "terminal"])
def test_stop_writer_siblings_need_a_stops_approval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    supplied: bool,
    linked: bool,
    suffix: str,
    tool: str,
) -> None:
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr("petasos.hermes.home.hermes_root", lambda: tmp_path)
    target = tmp_path / STOPS_NAME
    if linked:
        folder = tmp_path / "saved"
        folder.mkdir()
        target.symlink_to(folder / "saved.jsonl")
        target = folder / "saved.jsonl"
    config = PetasosConfig()
    guard = ToolCallGuard(Pipeline(config=config), FrequencyTracker(config), config)
    host = HostInfo(
        approve_directive=True,
        protected_paths=protected_paths if supplied else guard.selfmod_target_paths,
        guardrail_surface=guardrail_surface if supplied else guard._surface,
    )
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, host=host)
    enforcer.start()
    try:
        assert enforcer.settle(10)
        args = (
            {"command": f"mkdir {shlex.quote(str(target) + suffix)}"}
            if tool == "terminal"
            else {"path": str(target) + suffix, "content": ""}
        )
        decision = enforcer.tool_call(ToolCall(tool, args, session="talk"))
        assert isinstance(decision, Approve)
        assert enforcer._core.engine is not None
        hit = recognize(
            tool,
            args,
            protected=enforcer._core.engine.guard.selfmod_target_paths(),
            surface=enforcer._core.engine.guard._surface(),
        )
        assert hit is not None and hit.kind == "stops"
    finally:
        enforcer.close()


def test_a_home_with_no_place_of_its_own_gains_no_protected_siblings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A home that is not absolute is left out, and so are the lock and working copy beside it."""
    monkeypatch.chdir(tmp_path)
    config = PetasosConfig()
    home = HermesConfigResolution(path=Path("elsewhere") / "config.yaml", tier="root")
    guard = ToolCallGuard(Pipeline(config=config), FrequencyTracker(config), config, home=home)
    inside = os.path.normcase(str((tmp_path / "elsewhere").resolve()))
    assert not [path for path in guard.selfmod_target_paths() if path.startswith(inside)]


def test_doctor_checks_the_lock_used_through_a_stop_file_link(tmp_path: Path) -> None:
    target = tmp_path / "target.jsonl"
    add_stop(str(target), _ID, 1.0)
    (tmp_path / STOPS_NAME).symlink_to(target)
    (tmp_path / "target.jsonl.lock").unlink()
    (tmp_path / "target.jsonl.lock").mkdir()
    found = stops_check(tmp_path)
    assert found is not None and found.status == "warn"


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="Requires account file modes")
def test_readable_stops_hold_when_doctor_reports_an_append_failure(tmp_path: Path) -> None:
    _stop(tmp_path, _ID)
    path = tmp_path / STOPS_NAME
    path.chmod(0o400)
    config = PetasosConfig()
    snapshot = SettingsSnapshot(armed=True, config=config, secrets=Secrets(), token=1)
    enforcer = Enforcer(lambda: snapshot, stops_path=str(path))
    try:
        found = stops_check(tmp_path)
        assert found is not None and found.status == "warn"
        enforcer.start()
        assert enforcer.settle(10)
        assert isinstance(
            enforcer.tool_call(ToolCall("terminal", {"command": "ls"}, session=_ID)), Block
        )
        assert "saved" in found.meaning and "lifted" in found.meaning
        assert "do not hold" not in found.meaning
    finally:
        enforcer.close()
        path.chmod(0o600)
