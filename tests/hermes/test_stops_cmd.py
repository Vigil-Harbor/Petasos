"""``petasos stops`` lists the stopped conversations, and ``stops lift`` lets one go on."""

from __future__ import annotations

import argparse
import base64
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from petasos.cli import main
from petasos.config.sections import PetasosConfig
from petasos.enforce.events import verification_key, verify_event
from petasos.enforce.stops import LIFTED, STOPPED, StopLine, add_stop_line, read_stops
from petasos.guard.guard import ToolCallGuard
from petasos.guard.surface import path_kind
from petasos.hermes.commands import install_registered_cli, run_registered
from petasos.hermes.dashboard.words import describe_event
from petasos.hermes.home import EVENTS_NAME, STOPS_NAME
from petasos.hermes.plugin import protected_paths
from petasos.hermes.stops_cmd import lift_command, stops_check
from petasos.pipeline import Pipeline
from petasos.session.frequency import FrequencyTracker
from tests.hermes.conftest import healthy_home

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

_ID = "20261223_101500_ab12cd"
_OTHER = "20261223_111500_ef34ab"


def _stop(home: Path, *ids: str) -> None:
    for number, key in enumerate(ids):
        add_stop_line(str(home / STOPS_NAME), key, StopLine(STOPPED, 1_700_000_000.0 + number))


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
    assert f"stops lift --home {tmp_path}" in out.replace('"', "").replace("'", "")


def test_the_list_works_when_hermes_cannot_say_more(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], run: Callable[[list[str]], int]
) -> None:
    assert run(["stops", "--home", str(tmp_path)]) == 0
    assert "No conversation is stopped." in capsys.readouterr().out
    _stop(tmp_path, "a\x1b[2Jb")
    with (tmp_path / STOPS_NAME).open("ab") as handle:
        handle.write(b"not a line\n")
    assert run(["stops", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "a?[2Jb  stopped" in out and "\x1b" not in out
    assert "could not be read, and may name others: 1" in out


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


def test_the_command_in_the_message_lifts_the_stop(tmp_path: Path) -> None:
    text = lift_command(_ID, None)
    assert text == f"hermes petasos stops lift {_ID}"
    assert "--home" in lift_command(_ID, tmp_path)


def test_doctor_says_what_is_stopped_and_what_is_wrong(tmp_path: Path) -> None:
    assert stops_check(tmp_path) is None
    assert not (tmp_path / STOPS_NAME).exists()
    _stop(tmp_path, _ID, _OTHER)
    found = stops_check(tmp_path)
    assert found is not None and found.status == "info" and "2" in found.summary
    with (tmp_path / STOPS_NAME).open("ab") as handle:
        handle.write(b"not a line\n")
    found = stops_check(tmp_path)
    assert found is not None and found.status == "warn" and "not read: 1" in found.summary
    (tmp_path / STOPS_NAME).unlink()
    (tmp_path / STOPS_NAME).mkdir()
    found = stops_check(tmp_path)
    assert found is not None and found.status == "warn" and "cannot be used" in found.summary


def test_the_doctor_report_holds_the_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    _stop(home, _ID)
    assert main(["doctor", "--home", str(home)]) == 0
    assert "Conversations stopped until a person lifts the stop: 1." in capsys.readouterr().out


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

    wanted = resolved(home / STOPS_NAME for home in homes)
    assert wanted <= resolved(protected_paths())
    assert wanted <= resolved(guard.selfmod_target_paths())
    assert {path_kind(path) for path in wanted} == {"stops"}
