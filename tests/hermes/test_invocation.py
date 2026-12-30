"""Advice follows the entry point and never leaks into the next invocation."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from dataclasses import replace
from types import ModuleType
from typing import TYPE_CHECKING

import pytest

from petasos.hermes.commands import _parser, install_registered_cli, main, run_registered
from petasos.hermes.doctor import examine
from petasos.hermes.doctor_support import install_command
from petasos.hermes.home import hermes_root
from petasos.hermes.invocation import (
    RELEASED_COMMAND,
    advice_home,
    command,
    in_home,
    invocation,
    quote_path,
)
from petasos.hermes.target import profile_home
from petasos.scanners.registry import REGISTRY, BuildContext
from tests.hermes.conftest import enabled_config, healthy_home, write_config

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.model import Scanner


def _registered_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hermes petasos")
    install_registered_cli(parser)
    return parser


@pytest.mark.parametrize("registered", [True, False])
def test_doctor_advice_follows_the_entry_point(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    registered: bool,
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    text = enabled_config().replace(
        "overrides: {}",
        'overrides:\n          scanners:\n            prompt_guard:\n              enabled: "on"'
        '\n            semgrep:\n              enabled: "on"',
    )
    write_config(home, text)

    def missing(_section: object, _context: BuildContext) -> Scanner:
        raise ImportError("No module named 'transformers'")

    registry = tuple(
        replace(spec, build=missing) if spec.id == "prompt_guard" else spec for spec in REGISTRY
    )
    monkeypatch.setattr(
        "petasos.hermes.commands.examine",
        lambda home, **kwargs: examine(home, registry=registry, **kwargs),
    )
    args = ["doctor", "--json", "--home", str(home)]
    code = run_registered(_registered_parser().parse_args(args)) if registered else main(args)
    report = json.loads(capsys.readouterr().out)
    assert code == report["exit_code"]
    prefix = "hermes petasos" if registered else "petasos"
    scanner = next(row for row in report["detail"]["scanners"] if row["id"] == "prompt_guard")
    # The operator named the home, so each suggested command names it too.
    named = f" --home {quote_path(home)}"
    if registered:
        # Hermes started in the usual home, so the command does as well.
        assert "HERMES_HOME" not in scanner["fix"]
    assert scanner["fix"] == f"{prefix} scanner add prompt_guard{named}"
    checks = {row["id"]: row for row in report["checks"]}
    assert checks["scanner_semgrep"]["next_step"] == (
        f"{prefix} config set scanners.semgrep.enabled off{named}"
    )
    assert command("doctor") == "petasos doctor"
    library_report = examine(home, home_reason="test", registry=registry)
    library_rows = library_report.detail["scanners"]
    assert isinstance(library_rows, list)
    scanner = next(row for row in library_rows if row["id"] == "prompt_guard")
    assert scanner["fix"] == "petasos scanner add prompt_guard"


@pytest.mark.parametrize("registered", [True, False])
def test_install_advice_follows_the_entry_point(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], registered: bool
) -> None:
    args = ["doctor", "--json", "--home", str(tmp_path)]
    if registered:
        run_registered(_registered_parser().parse_args(args))
    else:
        main(args)
    report = json.loads(capsys.readouterr().out)
    files = next(row for row in report["checks"] if row["id"] == "plugin_files")
    checkout = f"petasos hermes install --home {tmp_path}"
    if registered:
        assert RELEASED_COMMAND in files["next_step"]
        assert checkout in files["next_step"]
        assert "hermes petasos install" not in files["next_step"]
        assert "--force" not in files["next_step"]
    else:
        assert files["next_step"] == checkout


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize("args", [["scanner", "add"], ["scanner", "remove"], ["config", "set"]])
def test_parser_help_uses_its_invocation(
    registered: bool, args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _registered_parser() if registered else _parser()
    with pytest.raises(SystemExit) as caught:
        parser.parse_args([*args, "--help"])
    assert caught.value.code == 0
    output = " ".join(capsys.readouterr().out.split())
    prefix = "hermes petasos" if registered else "petasos"
    assert f"Example: {prefix} {' '.join(args)}" in output
    assert output.startswith(f"usage: {prefix} {' '.join(args)}")


@pytest.mark.parametrize("args", [["scanner"], ["config"]])
def test_incomplete_registered_commands_name_registered_help(
    args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_registered(_registered_parser().parse_args(args)) == 2
    assert f"hermes petasos {args[0]}" in capsys.readouterr().err
    assert main(args) == 2
    assert "hermes petasos" not in capsys.readouterr().err


@pytest.mark.parametrize("verb", ["install", "refresh", "pin", "unpin"])
def test_host_commands_keep_flags_and_restore_context(verb: str) -> None:
    tail = f"hermes {verb} --home 'two words' --profile work"
    with pytest.raises(RuntimeError), invocation(registered=True):
        assert command(tail) == f"hermes petasos {verb} --home 'two words' --profile work"
        with invocation(registered=False):
            assert command(tail) == f"petasos {tail}"
        assert command("doctor") == "hermes petasos doctor"
        raise RuntimeError("restore on failure")
    assert command(tail) == f"petasos {tail}"


def test_a_plain_doctor_run_names_no_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A plain command reaches the account's default Hermes home."""
    from petasos.hermes.home import hermes_root

    home = healthy_home(hermes_root(), monkeypatch)
    monkeypatch.setenv("HERMES_HOME", str(home))
    code = main(["doctor", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert code == report["exit_code"]
    for row in report["detail"]["scanners"]:
        assert "--home" not in str(row.get("fix") or "")


def test_a_home_is_named_only_when_a_plain_command_would_miss_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = hermes_root()
    monkeypatch.delenv("HERMES_HOME", raising=False)
    assert command("doctor", home=root) == "petasos doctor"
    assert "--home" in command("doctor", home=tmp_path / "other")
    # This shell points somewhere else, and so does the next command typed in it.
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "other"))
    assert "--home" in command("doctor", home=root)


def test_a_profile_of_the_usual_root_is_named_the_way_every_shell_accepts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = hermes_root()
    coder = root / "profiles" / "coder"
    coder.mkdir(parents=True)
    line = "hermes plugins enable petasos"
    # Hermes sets this in its own process. The person's next shell has none.
    monkeypatch.setenv("HERMES_HOME", str(coder))
    assert in_home(coder, line) == "hermes -p coder plugins enable petasos"
    # Hermes refuses -p for a profile it does not have.
    assert "HERMES_HOME" in in_home(root / "profiles" / "new", line)

    (root / "active_profile").write_text("coder", encoding="utf-8")
    assert in_home(coder, line) == line
    assert in_home(root, line) == "hermes -p default plugins enable petasos"

    # A shell that points at another home would look for the profile there.
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "other"))
    assert "HERMES_HOME" in in_home(coder, line)


def test_doctor_on_the_home_in_hermes_home_does_not_read_the_account_s_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    own = hermes_root()
    own.mkdir(parents=True, exist_ok=True)
    (own / "active_profile").write_text("work", encoding="utf-8")
    (own / "profiles" / "work").mkdir(parents=True)
    home = healthy_home(tmp_path / "throwaway", monkeypatch)
    monkeypatch.setenv("HERMES_HOME", str(home))
    opened: list[str] = []

    def watch(event: str, args: tuple[object, ...]) -> None:
        if event == "open" and watching and str(args[0]).startswith(str(own)):
            opened.append(str(args[0]))

    # An audit hook cannot be removed, so it only records during this run.
    watching = True
    sys.addaudithook(watch)
    main(["doctor"])
    watching = False
    assert opened == []
    assert str(home) in capsys.readouterr().out


def _as_hermes(monkeypatch: pytest.MonkeyPatch, words: list[str]) -> int:
    """Run ``hermes ...`` the way Hermes does: take the profile flag off, then start there."""
    typed = None
    left = list(words)
    for flag in ("-p", "--profile"):
        if typed is None and flag in left:
            at = left.index(flag)
            typed = left[at + 1]
            del left[at : at + 2]
    root = hermes_root()
    if typed not in (None, "default"):
        assert (root / "profiles" / str(typed)).is_dir(), "Hermes has no such profile"
    monkeypatch.delenv("HERMES_HOME", raising=False)
    if typed is not None:
        monkeypatch.setenv("HERMES_HOME", str(profile_home(root, typed)))
    hermes = ModuleType("hermes_cli.main")
    hermes.explicit_cli_profile = lambda: typed  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hermes_cli.main", hermes)
    monkeypatch.setattr(sys, "argv", ["hermes", *left])
    monkeypatch.setattr(sys, "orig_argv", ["python", "hermes", *words])
    started = profile_home(root, typed or "default")
    assert (started / "plugins" / "petasos").is_dir(), "Hermes has no petasos command there"
    return run_registered(_registered_parser().parse_args(left[left.index("petasos") + 1 :]))


def test_a_profile_flag_hermes_removed_still_picks_the_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Hermes takes ``--profile`` off the command line, and ``--home`` replaces its choice."""
    healthy_home(hermes_root(), monkeypatch)
    healthy_home(hermes_root() / "profiles" / "coder", monkeypatch)
    coder = tmp_path / "profiles" / "coder"
    healthy_home(coder, monkeypatch)
    named = ["petasos", "doctor", "--json", "--home", str(tmp_path)]
    _as_hermes(monkeypatch, [*named, "--profile", "coder"])
    report = json.loads(capsys.readouterr().out)
    assert report["home"] == str(coder)
    assert report["home_reason"] == "profile coder, under the home you named with --home"
    # In front, it says where Hermes starts. The home that was named stays the one read.
    _as_hermes(monkeypatch, ["-p", "coder", *named])
    assert json.loads(capsys.readouterr().out)["home"] == str(tmp_path)


def test_a_printed_command_starts_hermes_where_petasos_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Hermes knows ``petasos`` only in a profile that has it, and looks before ``--home``."""
    work = healthy_home(hermes_root() / "profiles" / "work", monkeypatch)
    hermes_root().joinpath("config.yaml").touch()
    other = healthy_home(tmp_path / "other", monkeypatch)
    for home, asked in ((work, []), (other, ["--home", str(other)])):
        _as_hermes(monkeypatch, ["-p", "work", "petasos", "doctor", *asked])
        first = capsys.readouterr().out
        printed = first.rpartition("run ")[2].strip()
        assert printed.startswith("hermes -p work petasos doctor --verbose")
        words = [word.strip("'") for word in shlex.split(printed, posix=False)]
        _as_hermes(monkeypatch, words[1:])
        assert f"Home: {home} " in capsys.readouterr().out

    # The dashboard shows a profile that has the tab, so Hermes can start there.
    monkeypatch.delenv("HERMES_HOME")
    with invocation(registered=True), advice_home(work):
        assert command("scanner add presidio") == "hermes -p work petasos scanner add presidio"


def test_a_command_to_run_later_starts_where_petasos_is_from_any_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By then the person can have moved to a profile where Hermes has no ``petasos``."""
    root = healthy_home(hermes_root(), monkeypatch)
    monkeypatch.delenv("HERMES_HOME", raising=False)
    seen: list[str] = []

    def record(argv: list[str] | None = None, **_kwargs: object) -> int:
        seen.append(command("scanner add presidio", home=root, always_named=True))
        return 0

    monkeypatch.setattr("petasos.hermes.commands._dispatch_registered", record)
    _as_hermes(monkeypatch, ["petasos", "doctor"])
    with invocation(registered=True):  # The dashboard, which no profile was typed for.
        seen.append(command("scanner add presidio", home=root, always_named=True))
    # Hermes takes -p before it looks for the command, whichever profile was chosen since.
    start = "hermes -p default petasos scanner add presidio --home "
    assert seen == [start + quote_path(root)] * 2


def test_the_reinstall_doctor_names_puts_back_the_scanners_a_person_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("petasos.hermes.dashboard.manifest.tab_source", lambda: None)
    project = tmp_path / "plugins" / "petasos" / "pyproject.toml"
    project.parent.mkdir(parents=True)
    project.write_text('dependencies = ["petasos>=0.6.0"]\n', encoding="utf-8")
    assert install_command(tmp_path).endswith("--force")
    project.write_text('dependencies = ["petasos[presidio]>=0.6.0"]\n', encoding="utf-8")
    reinstall, _, again = install_command(tmp_path).partition("--force; ")
    assert "hermes plugins install" in reinstall
    assert again.endswith("hermes petasos scanner add presidio") and str(tmp_path) in again
