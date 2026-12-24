"""A chain of ``cd`` costs what its length does, and hides no change.

The work is counted, not timed. Every command is a guard input only.
"""

from __future__ import annotations

import math
import os
from base64 import b64encode
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from petasos.config.secrets import Secrets
from petasos.config.sections import PetasosConfig
from petasos.guard import bounds, disk, guardrail, shell, uploads
from petasos.guard.bounds import _TOO_LONG
from petasos.guard.directories import most_climbs
from petasos.guard.guard import ToolCallGuard
from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface
from petasos.pipeline import Pipeline
from petasos.scanners.minimal import MinimalScanner

if TYPE_CHECKING:
    from collections.abc import Callable

    from petasos.guard.surface import GuardrailHit

_CHANGE = "hermes plugins disable petasos"


def _hit(tmp_path: Path, command: str, cwd: str = "work") -> GuardrailHit | None:
    """``@`` stands for the Hermes home."""
    home = tmp_path / "hermes"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    (tmp_path / "work").mkdir(exist_ok=True)
    config = str(home / "config.yaml")
    return recognize(
        "terminal",
        {"command": command.replace("@", home.as_posix())},
        protected=(config,),
        surface=hermes_surface(
            (config,), roots=(str(home),), environments=(str(tmp_path / "venv"),)
        ),
        package=(str(tmp_path / "pkg" / "petasos"),),
        # A name of its own for each, so a relative name is not found through them.
        environ={"HERMES_HOME": str(tmp_path / "other"), "HOME": str(tmp_path / "account")},
        cwd=str(tmp_path / cwd),
    )


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """How often a command was judged, and how often the disk was asked."""
    done = {"judged": 0, "looks": 0}
    judge, look = shell._one_command, disk.look

    def judged(*args: object, **options: object) -> object:
        done["judged"] += 1
        return judge(*args, **options)  # type: ignore[arg-type]

    def looked(*args: Any) -> Any:
        done["looks"] += 1
        return look(*args)

    monkeypatch.setattr(shell, "_one_command", judged)
    monkeypatch.setattr(disk, "look", looked)
    return done


@pytest.mark.parametrize(
    "chain",
    [
        lambda count: "cd aa; " * count,
        lambda count: "".join(f"cd a{index}; " for index in range(count)),
        lambda count: "".join(f"cd a{index} && " for index in range(count)),
        lambda count: "".join(f"cd /srv/a{index}; make; " for index in range(count)),
        lambda count: "pushd aa; " * count,
    ],
    ids=["one name", "many names", "and", "absolute", "pushd"],
)
def test_a_chain_of_folders_costs_what_its_length_does(
    tmp_path: Path, work: dict[str, int], chain: Callable[[int], str]
) -> None:
    for count in (100, 400, 1600):
        work.update(judged=0, looks=0)
        assert _hit(tmp_path, chain(count) + "rm x") is None
        # Each command is judged from a few folders at most, not from all before it.
        assert work["judged"] <= 6 * count + 20, count
        assert work["looks"] <= 6 * count + 200, count


def test_a_chain_that_cannot_be_followed_is_refused_after_little_work(
    tmp_path: Path, work: dict[str, int]
) -> None:
    for count in (400, 1600):
        work.update(judged=0, looks=0)
        hit = _hit(tmp_path, "cd a; cd ..; " * count + "rm x")
        assert hit is not None and hit.target == _TOO_LONG
        assert work["judged"] <= 20_000


def test_a_reading_that_takes_too_long_stops_and_asks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, work: dict[str, int]
) -> None:
    monkeypatch.setattr(bounds, "_MOST_SECONDS", -1.0)
    hit = _hit(tmp_path, "rm aa; " * 400)
    assert hit is not None and hit.target == _TOO_LONG
    assert work["judged"] <= 2
    named = _hit(tmp_path, "rm aa; " * 400 + _CHANGE)
    assert named is not None and named.target.startswith("hermes plugins disable")


class _SlowDisk:
    """A clock that each look at the disk moves on. The time each look began is kept.

    A look made while the protected paths are worked out has no end time and is free.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.clock = 0.0
        self.looks: list[float] = []
        # How long the look with this number takes, from 0.
        self.takes: Callable[[int], float] = lambda number: 1.2
        look = disk.look

        def slowly(work: Any, ask: Callable[[Any], Any], place: Any, unasked: Any) -> Any:
            def asked(place: Any) -> Any:
                if work.until != math.inf:
                    self.looks.append(self.clock)
                    self.clock += self.takes(len(self.looks) - 1)
                return ask(place)

            return look(work, asked, place, unasked)

        monkeypatch.setattr(disk, "look", slowly)
        monkeypatch.setattr(bounds, "_MOST_SECONDS", 5.0)
        monkeypatch.setattr("petasos.guard.bounds.time.monotonic", lambda: self.clock)


@pytest.fixture
def slow_disk(monkeypatch: pytest.MonkeyPatch) -> _SlowDisk:
    return _SlowDisk(monkeypatch)


@pytest.mark.parametrize("command", ["touch aa/bb", "cd aa; cat bb", "ls ../aa/bb/cc"])
def test_a_look_at_the_disk_that_returns_late_ends_the_reading(
    tmp_path: Path, slow_disk: _SlowDisk, command: str
) -> None:
    slow_disk.takes = lambda number: 0.0
    assert _hit(tmp_path, command) is None
    for late in range(len(slow_disk.looks) - 1):
        slow_disk.looks.clear()
        slow_disk.takes = lambda number, late=late: 6.0 if number == late else 0.0  # type: ignore[misc]
        hit = _hit(tmp_path, command)
        assert hit is not None and hit.target == _TOO_LONG
        # It did not look again.
        assert len(slow_disk.looks) == late + 1


_NAMES = [f"f{n}" for n in range(12)]


@pytest.mark.parametrize(
    "command",
    [
        "touch " + "/".join("abcdefghijkl"),
        "touch " + " ".join(_NAMES),
        "cd " + "/".join("abcdefghijkl") + "; ls",
        "cp -r f0 " + "/".join("abcdefghijkl"),
        "cp -r " + " ".join(_NAMES) + " dest",
        "mv " + " ".join(_NAMES) + " dest",
        "cp -r d* dest",
        "ln -s " + " ".join(_NAMES) + " dest",
        "rm " + " ".join(_NAMES),
        "rm -r {" + ",".join(_NAMES) + "}",
        "rmdir " + " ".join(_NAMES),
        "mkdir " + " ".join(_NAMES),
        "rm " + " ".join(f"{name}*/x" for name in "abcdefghijkl"),
        "; ".join(f"uv pip install --python {name}/bin/python x" for name in _NAMES),
        "python -c 'import shutil; " + "; ".join(f'shutil.rmtree("{n}")' for n in _NAMES) + "'",
    ],
    ids=[
        "one deep path",
        "many paths",
        "cd",
        "copy",
        "copy many",
        "move many",
        "copy a wildcard",
        "link many",
        "rm",
        "braces",
        "rmdir",
        "mkdir",
        "wildcards",
        "install",
        "python",
    ],
)
def test_twelve_slow_looks_stop_at_the_first_after_five_seconds(
    tmp_path: Path, slow_disk: _SlowDisk, command: str
) -> None:
    work = tmp_path / "work"
    (work / Path(*"abcdefghijkl")).mkdir(parents=True)
    for name in ("dest", *_NAMES):
        (work / name).mkdir()
    hit = _hit(tmp_path, command)
    assert hit is not None and hit.target == _TOO_LONG
    # The fifth begins at 4.8 seconds and returns at 6. No other begins.
    assert len(slow_disk.looks) == 5


@pytest.mark.parametrize("names", [" ".join(_NAMES), "{" + ",".join(_NAMES) + "}", "*/*"])
def test_the_upload_reading_stops_after_five_slow_seconds_too(
    tmp_path: Path, slow_disk: _SlowDisk, names: str
) -> None:
    for name in _NAMES:
        (tmp_path / name).mkdir()
    sent = uploads._senders(
        "terminal", {"command": f"scp {names} host:"}, env={}, cwd=str(tmp_path)
    )
    assert [item.program for item in sent] == ["scp"]
    assert len(slow_disk.looks) == 5


def test_a_list_of_paths_in_a_call_stops_after_five_slow_seconds_too(
    tmp_path: Path, slow_disk: _SlowDisk
) -> None:
    config = PetasosConfig()
    pipe = Pipeline(scanners=[MinimalScanner()], config=config)
    guard = ToolCallGuard(
        pipe,
        pipe._frequency_tracker,
        config,
        secrets=Secrets(session_secret=b"a" * 32),
        protected_paths=lambda: [str(tmp_path / "hermes" / "config.yaml")],
    )
    paths_named = [str(tmp_path / name) for name in _NAMES]
    found = guard._classify_selfmod("some_tool", {"paths": paths_named})
    assert found is not None and getattr(found, "target", None) == _TOO_LONG
    assert len(slow_disk.looks) == 5


def test_a_reading_that_ends_late_keeps_its_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]
    read = guardrail._first_change

    def slow(*args: object) -> object:
        found = read(*args)  # type: ignore[arg-type]
        clock[0] += 6.0
        return found

    monkeypatch.setattr(guardrail, "_first_change", slow)
    monkeypatch.setattr(bounds, "_MOST_SECONDS", 5.0)
    monkeypatch.setattr("petasos.guard.bounds.time.monotonic", lambda: clock[0])
    assert _hit(tmp_path, "touch aa") is None
    assert _hit(tmp_path, _CHANGE) is not None


@pytest.mark.parametrize(
    "command",
    [
        "cd a; cd ..; " * 400 + _CHANGE,
        "cd a; cd ..; " * 400 + "sudo /opt/bin/hermes plugins disable petasos",
        "echo " + "config " * 20_000 + "; " + _CHANGE,
        _CHANGE + "; " + "cd a; cd ..; " * 400,
    ],
    ids=["chain", "wrapped", "words", "first"],
)
def test_a_change_named_in_a_text_too_long_to_read_wins(tmp_path: Path, command: str) -> None:
    hit = _hit(tmp_path, command)
    assert hit is not None and hit.target.startswith("hermes plugins disable")


def test_a_long_text_that_names_only_reads_stays_a_question(tmp_path: Path) -> None:
    for read in (
        "hermes plugins list",
        "hermes gateway restart --help",
        "hermes update --check",
    ):
        hit = _hit(tmp_path, "cd a; cd ..; " * 400 + read)
        assert hit is not None and hit.target == _TOO_LONG, read


def test_a_chain_of_three_thousand_folders_is_read_and_quiet(tmp_path: Path) -> None:
    chain = "cd aa; " * 3000
    assert _hit(tmp_path, chain + "rm x") is None
    hit = _hit(tmp_path, chain + _CHANGE)
    assert hit is not None and hit.target.startswith("hermes plugins disable")


@pytest.mark.parametrize("real", [False, True], ids=["missing", "real"])
@pytest.mark.parametrize(
    "step",
    [
        "cd p{0}; npm test; cd ..",
        "cd pkgs/p{0} && make && cd ../..",
        "(cd p{0} && npm test)",
        'cd p{0}; echo "$(git -C src log -{0})"; cd ..',
        "cd p{0}; echo 'make {0}' | sh; cd ..",
    ],
    ids=["plain", "and", "subshell", "substitution", "piped"],
)
def test_a_script_over_sixteen_projects_is_read_and_quiet(
    tmp_path: Path, work: dict[str, int], step: str, real: bool
) -> None:
    if real:
        for index in range(16):
            (tmp_path / "work" / f"p{index}" / "src").mkdir(parents=True)
            (tmp_path / "work" / "pkgs" / f"p{index}").mkdir(parents=True)
    script = "; ".join(step.format(index) for index in range(16))
    assert _hit(tmp_path, script) is None
    # Each script is judged in the folders that can lead it somewhere, not in all.
    assert work["judged"] <= 8_000
    hit = _hit(tmp_path, f"{script}; {_CHANGE}")
    assert hit is not None and hit.target.startswith("hermes plugins disable")


@pytest.mark.parametrize(
    "command",
    [
        "cd aa; " * 100 + _CHANGE,
        "cd aa; " * 100 + "touch @/config.yaml",
        # The folder is not there, so the shell may still be where it was.
        "cd ../hermes; cd aa; cd bb; touch config.yaml",
        "cd ../hermes; cd aa; cd bb; touch ../../config.yaml",
        "cd aa/bb/cc; touch ../../../../hermes/config.yaml",
        "cd aa; cd bb; cd ../..; cd ../hermes; touch config.yaml",
        "cd aa; cd bb; cd '.'.; cd .'.'; cd .\\./hermes; touch config.yaml",
        "u=..; cd aa; cd bb; cd $u/$u/$u/hermes; touch config.yaml",
        "cd aa; cd bb; sh -c 'cd ../../../hermes; touch config.yaml'",
        "cd aa; cd bb; python - <<'E'\nopen('../../../hermes/config.yaml', 'w')\nE",
        # Inside a protected folder, however far down.
        "cd ../pkg/petasos; cd aa; cd bb; cd cc; rm x",
        # A link made in a folder that is not there yet.
        "mkdir aa; (cd aa; ln -s @ l); touch aa/l/config.yaml",
        "mkdir -p aa/bb; (cd aa; cd bb; ln -s @ l); touch aa/bb/l/config.yaml",
        "powershell -Command 'cd aa; cd bb; cd ../../../hermes; Set-Content config.yaml x'",
    ],
)
def test_a_change_after_a_chain_is_found(tmp_path: Path, command: str) -> None:
    (tmp_path / "hermes" / "plugins" / "petasos").mkdir(parents=True)
    hit = _hit(tmp_path, command)
    assert hit is not None and hit.target != _TOO_LONG


def _encoded(text: str, encoding: str = "utf-8") -> str:
    return b64encode(text.encode(encoding)).decode()


@pytest.mark.parametrize(
    "run",
    [
        lambda path: f"rm {path}",
        lambda path: f"echo {_encoded(f'rm {path}')} | base64 -d | sh",
        lambda path: f'eval "$(echo {_encoded(f"rm {path}")} | base64 -d)"',
        lambda path: f"echo '{f'rm {path}'[::-1]}' | rev | sh",
        lambda path: f"echo 'rm {path}' > x.sh; sh x.sh",
        lambda path: f'echo "$(rm {path})"',
        lambda path: f"echo {path} | xargs rm",
        lambda path: f"powershell -EncodedCommand {_encoded(f'Remove-Item {path}', 'utf-16-le')}",
    ],
    ids=["plain", "decoded", "eval", "reversed", "file", "quoted", "xargs", "powershell"],
)
@pytest.mark.parametrize("enter", ["cd a/b/c", "cd a; cd b; cd c", "cd a && cd b && cd c"])
def test_text_a_command_runs_is_read_in_the_folder_it_went_to(
    tmp_path: Path, enter: str, run: Callable[[str], str]
) -> None:
    """Also when only the text it decodes shows that it climbs back out."""
    start = f"mkdir -p a/b/c; {enter}; "
    hit = _hit(tmp_path, start + run("../../../../hermes/config.yaml"))
    assert hit is not None and hit.target.endswith("config.yaml")
    assert _hit(tmp_path, start + run("../../../../other/config.yaml")) is None


def test_the_folder_the_call_starts_in_need_not_be_there(tmp_path: Path) -> None:
    command = "cd aa; cd ../../hermes; touch config.yaml"
    assert _hit(tmp_path, command, cwd="missing") is not None


@pytest.mark.parametrize(
    "command",
    [
        "CDPATH=@ cd plugins; rm ../config.yaml",
        "export CDPATH=@; cd plugins && rm ../config.yaml",
        "declare -x CDPATH=@; pushd plugins; rm ../config.yaml",
        "X=@; CDPATH=$X cd plugins; rm ../config.yaml",
        "env CDPATH=@ bash -c 'cd plugins; rm ../config.yaml'",
        "CDPATH=.:~/../hermes cd plugins; echo x > ../config.yaml",
        "CDPATH+=:~/../hermes; cd plugins; rm ../config.yaml",
        "CDPATH=@:src cd plugins; rm ../config.yaml",
        "CDPATH=src:@ cd plugins; rm ../config.yaml",
        "CDPATH='src;@' cd plugins; rm ../config.yaml",
    ],
)
def test_a_folder_entered_through_cdpath_is_followed(tmp_path: Path, command: str) -> None:
    hit = _hit(tmp_path, command)
    assert hit is not None and hit.target.endswith("config.yaml")


@pytest.mark.skipif(os.name != "nt", reason="drive letters")
@pytest.mark.parametrize("listed", ["{0}", "{0}:{1}", "{1}:{0}", "src:{0}", "{0};{1}", "{2}:{1}"])
def test_drive_letters_in_cdpath_are_read(tmp_path: Path, listed: str) -> None:
    home = tmp_path / "hermes"
    bash = f"/{home.drive[0].lower()}{home.as_posix()[2:]}"
    for name in (home.as_posix(), str(home), bash):
        value = listed.format(name, "C:/other", "/c/other:" + name)
        assert _hit(tmp_path, f"CDPATH='{value}' cd plugins; rm ../config.yaml") is not None
        assert _hit(tmp_path, f"CDPATH='{value}' cd plugins; rm ../notes.txt") is None


@pytest.mark.parametrize(
    "command",
    [
        "CDPATH=@ cd plugins; cat ../config.yaml",
        "CDPATH=@ cd ./plugins; rm ../config.yaml",
        "CDPATH=src cd app; rm ../config.toml",
        "CDPATH= cd -- src && rm ../build.log",
        "export CDPATH=.:~/projects; cd app && make",
    ],
)
def test_an_ordinary_use_of_cdpath_is_quiet(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize(
    ("text", "least"),
    [
        ("cd aa", 0),
        ("cd ../..", 2),
        ("cd '.''.'/.\\.", 2),
        ("p=../..; cd $p/$p", 4),
        ("cd .*/.*", 2),
        ("cd $'\\x2e\\x2e'", 1),
        ("cd .{.,}", 1),
    ],
)
def test_no_climb_is_missed(text: str, least: int) -> None:
    assert most_climbs(text) >= least
