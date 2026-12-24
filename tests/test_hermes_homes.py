"""Which Hermes test homes a harness run removes, and what it refuses to delete.

These run in the default suite, so the list of running processes is always made up.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="the Hermes harness requires POSIX")

from tests.hermes_host import dashboard_server, homes  # noqa: E402
from tests.hermes_host import prepare_sandbox as prep  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
_SCAN = homes.processes

_NO_PROCESSES = """
from tests.hermes_host import homes
homes.processes = lambda _sandbox: []
"""

_SUITE = """
import pytest
from tests.hermes_host.client import fresh_home

@pytest.fixture(scope="module")
def shared(hermes_sandbox):
    home = fresh_home(hermes_sandbox, "shared")
    yield home
    assert home.is_dir(), "removed while its module still used it"

@pytest.fixture
def own(hermes_sandbox):
    return fresh_home(hermes_sandbox, "own")

def test_first(shared, own):
    (own / "installs").mkdir()

def test_second(shared, own, hermes_sandbox):
    assert shared.is_dir()
    assert len(list((hermes_sandbox / "homes").glob("own-*"))) == 1
    fresh_home(hermes_sandbox, "in-the-test")
"""


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    """The files the harness looks for, with no Hermes behind them."""
    root = tmp_path.resolve() / "sandbox"
    for name in ("bin/with-sandbox", "venv/bin/python"):
        (root / name).parent.mkdir(parents=True)
        (root / name).touch()
    (root / "homes").mkdir()
    return root


@pytest.fixture(autouse=True)
def running(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The processes the cleanup sees in this process. ``_run`` passes its own."""
    listed: list[bytes] = []
    monkeypatch.setattr(homes, "processes", lambda _sandbox: listed)
    return listed


def _run(sandbox: Path, body: str, **extra: str) -> tuple[int, list[str], str]:
    """Run ``body`` as a harness test file. Returns the homes left, without their ids."""
    suite = sandbox.parent / "test_suite.py"
    suite.write_text(_NO_PROCESSES + body, encoding="utf-8")
    env = os.environ | {"PETASOS_HERMES_SANDBOX": str(sandbox), homes.KEEP_ENV: ""} | extra
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    command += ["-p", "tests.hermes_host.conftest", "--rootdir", str(sandbox.parent), str(suite)]
    done = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    left = sorted(path.name.rpartition("-")[0] for path in (sandbox / "homes").iterdir())
    return done.returncode, left, done.stdout


def test_a_passing_run_leaves_no_home(sandbox: Path) -> None:
    code, left, output = _run(sandbox, _SUITE)
    assert code == 0, output
    assert left == []


def test_a_failing_test_keeps_its_home_and_the_run_says_where(sandbox: Path) -> None:
    body = _SUITE + "\ndef test_third(own):\n    raise AssertionError\n"
    code, left, output = _run(sandbox, body)
    assert code == 1, output
    # The module's shared home may be what the failure is about, so it stays too.
    assert left == ["own", "shared"]
    for home in (sandbox / "homes").iterdir():
        assert str(home) in output


def test_a_run_that_stops_at_its_first_failure_keeps_only_what_failed(sandbox: Path) -> None:
    body = (
        "from tests.hermes_host.client import fresh_home\n"
        "def test_passes(hermes_sandbox):\n    fresh_home(hermes_sandbox, 'passed')\n"
        "def test_stops(hermes_sandbox):\n"
        "    fresh_home(hermes_sandbox, 'stopped')\n    raise KeyboardInterrupt\n"
        "def test_never_runs(hermes_sandbox):\n    fresh_home(hermes_sandbox, 'never')\n"
    )
    _code, left, output = _run(sandbox, body)
    assert left == ["stopped"], output


def test_homes_are_kept_on_request(sandbox: Path) -> None:
    body = (
        "from tests.hermes_host.client import fresh_home\n"
        "def test_passes(hermes_sandbox):\n    fresh_home(hermes_sandbox, 'passed')\n"
    )
    for number in range(homes.KEPT_FROM_EARLIER + 1):
        (sandbox / "homes" / f"earlier-{number}").mkdir()
    code, left, output = _run(sandbox, body, **{homes.KEEP_ENV: "1"})
    assert code == 0, output
    assert left == ["earlier"] * (homes.KEPT_FROM_EARLIER + 1) + ["passed"]


def test_repeated_failures_do_not_pile_up(sandbox: Path) -> None:
    body = (
        "from tests.hermes_host.client import fresh_home\n"
        "def test_fails(hermes_sandbox):\n"
        "    fresh_home(hermes_sandbox, 'failed')\n    raise AssertionError\n"
    )
    for age in range(homes.KEPT_FROM_EARLIER + 3):
        old = sandbox / "homes" / f"old{age}-0"
        old.mkdir()
        os.utime(old, (1_000_000 - age, 1_000_000 - age))
    _code, left, output = _run(sandbox, body)
    newest = [f"old{age}" for age in range(homes.KEPT_FROM_EARLIER)]
    assert left == ["failed", *newest], output


def test_a_run_does_not_prune_a_sandbox_another_run_is_using(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(homes, "_locks", {})
    monkeypatch.setattr(homes, "_created", [])
    for number in range(homes.KEPT_FROM_EARLIER + 3):
        (sandbox / "homes" / f"other{number}-0").mkdir()
    homes.record(sandbox, sandbox / "homes" / "other0-0")
    code, left, output = _run(sandbox, _SUITE)
    homes._locks[sandbox].close()
    assert code == 0, output
    assert len(left) == homes.KEPT_FROM_EARLIER + 3


def test_a_home_in_use_after_its_test_goes_when_the_process_ends(sandbox: Path) -> None:
    body = (
        "import os\n"
        "from tests.hermes_host.client import fresh_home\n"
        "def test_leaves_a_process(hermes_sandbox):\n"
        "    listings = [[os.fsencode(fresh_home(hermes_sandbox, 'busy'))]] * 2\n"
        "    homes.processes = lambda _sandbox: listings.pop() if listings else []\n"
    )
    code, left, output = _run(sandbox, body)
    assert code == 0, output
    assert left == [], output


def test_a_home_a_process_still_names_is_kept(sandbox: Path, running: list[bytes]) -> None:
    home = sandbox / "homes" / "busy-0"
    home.mkdir()
    running.append(b"python\0HERMES_HOME=" + os.fsencode(home) + b"\0")
    assert homes.remove(sandbox, home)
    assert home.is_dir()
    running.clear()
    assert homes.remove(sandbox, home) == ""
    assert not home.exists()


def test_the_scan_reports_only_processes_of_the_sandbox(
    sandbox: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs = {
        "1": sandbox / "venv/bin/python",
        "2": tmp_path / "live/venv/bin/python",
        "3": sandbox.with_name("sandbox-2") / "venv/bin/python",
    }
    for pid, program in programs.items():
        (tmp_path / "proc" / pid).mkdir(parents=True)
        (tmp_path / "proc" / pid / "cmdline").write_bytes(os.fsencode(program) + b"\0-m\0x\0")
        (tmp_path / "proc" / pid / "environ").write_bytes(b"PROCESS=" + pid.encode())
    monkeypatch.setattr(homes, "_PROC", tmp_path / "proc")
    seen = list(_SCAN(sandbox))
    assert len(seen) == 1
    assert seen[0].endswith(b"\0PROCESS=1")


class _Processes:
    """A process table of its own. A signal ends the process and reaches no real one."""

    def __init__(self, sandbox: Path, proc: Path) -> None:
        self.program = os.fsencode(sandbox / "venv/bin/python")
        self.proc = proc
        self.signalled: list[int] = []
        self.next: dict[int, tuple[int, bytes, Path]] = {}

    def start(self, pid: int, command: bytes, home: Path) -> None:
        entry = self.proc / str(pid)
        entry.mkdir(parents=True, exist_ok=True)
        (entry / "cmdline").write_bytes(self.program + b"\0hermes\0" + command + b"\0")
        (entry / "environ").write_bytes(b"A=1\0HERMES_HOME=" + os.fsencode(home) + b"\0B=2\0")

    def kill(self, pid: int, _signal: int) -> None:
        self.signalled.append(pid)
        shutil.rmtree(self.proc / str(pid))
        if pid in self.next:
            self.start(*self.next.pop(pid))


@pytest.fixture
def table(sandbox: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Processes:
    table = _Processes(sandbox, tmp_path / "proc")
    monkeypatch.setattr(homes, "_PROC", table.proc)
    monkeypatch.setattr(os, "kill", table.kill)
    return table


def test_only_a_gateway_on_the_named_home_is_stopped(sandbox: Path, table: _Processes) -> None:
    home = sandbox / "homes" / "dashboard-1"
    table.start(1, b"gateway\0run\0--quiet", home)
    table.start(2, b"gateway\0run", home / "profiles" / "work")
    table.start(3, b"gateway\0run", home.with_name("dashboard-1-debug"))
    table.start(4, b"gateway\0run\0" + os.fsencode(home), home.with_name("dashboard-2"))
    table.start(5, b"dashboard", home)
    assert sorted(homes.stop_gateways(sandbox, [home], wait=0)) == [1, 2]
    assert sorted(table.signalled) == [1, 2]


def test_a_gateway_found_only_while_stopping_is_reported(sandbox: Path, table: _Processes) -> None:
    home = sandbox / "homes" / "dashboard-1"
    table.start(1, b"gateway\0run", home)
    table.next[1] = (2, b"gateway\0run", home)
    assert homes.stop_gateways(sandbox, [home], wait=0) == [1, 2]
    assert table.signalled == [1, 2]


def test_a_process_id_reused_since_the_scan_is_not_signalled(
    sandbox: Path, table: _Processes, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = sandbox / "homes" / "dashboard-1"
    table.start(1, b"gateway\0run", home)
    listed = list(homes.scan(sandbox))
    table.start(1, b"dashboard", home)
    monkeypatch.setattr(homes, "scan", lambda _sandbox: listed)
    assert homes.stop_gateways(sandbox, [home], wait=0) == [1]
    assert table.signalled == []


def test_a_kept_home_is_still_searched_for_gateways(sandbox: Path) -> None:
    body = (
        "from tests.hermes_host import homes\n"
        "from tests.hermes_host.client import fresh_home\n"
        "def test_fails(hermes_sandbox):\n"
        "    fresh_home(hermes_sandbox, 'failed')\n"
        "    raise AssertionError\n"
        "def test_later(hermes_sandbox):\n"
        "    assert [home.name[:6] for home in homes.made] == ['failed']\n"
    )
    code, left, output = _run(sandbox, body)
    assert "1 failed, 1 passed" in output, (code, left, output)


def test_the_stop_command_refuses_a_process_of_another_sandbox(
    sandbox: Path, table: _Processes, monkeypatch: pytest.MonkeyPatch
) -> None:
    table.start(1, b"dashboard", sandbox / "homes" / "dashboard-1")
    monkeypatch.setattr(dashboard_server, "_group_alive", lambda _pid: True)

    def stop(pid: int) -> bool:
        table.signalled.append(pid)
        return True

    monkeypatch.setattr(dashboard_server, "stop", stop)
    with pytest.raises(SystemExit):
        dashboard_server.main(["stop", "--sandbox", str(sandbox.parent / "other"), "--pid", "1"])
    assert table.signalled == []
    assert dashboard_server.main(["stop", "--sandbox", str(sandbox), "--pid", "1"]) == 0
    assert table.signalled == [1]


def test_homes_behind_a_link_are_refused(sandbox: Path) -> None:
    (sandbox / "homes").rmdir()
    (sandbox / "elsewhere").mkdir()
    (sandbox / "homes").symlink_to(sandbox / "elsewhere")
    code, _left, output = _run(sandbox, _SUITE)
    assert code == 1
    assert "it is a link" in output
    assert "INTERNALERROR" not in output
    assert list((sandbox / "elsewhere").iterdir()) == []


def test_deletion_stays_directly_inside_the_sandbox_homes(sandbox: Path, tmp_path: Path) -> None:
    outside = tmp_path.resolve() / "outside"
    (outside / "one").mkdir(parents=True)
    link = sandbox / "homes" / "link"
    link.symlink_to(outside)
    nested = sandbox / "homes" / "home" / "profiles"
    nested.mkdir(parents=True)
    for path in (outside, link, link / "one", nested, sandbox / "homes", sandbox / "homes" / ".."):
        with pytest.raises(RuntimeError, match="refusing"):
            homes.remove(sandbox, path)
    # A link inside a home goes with the home; what it points at does not.
    (nested / "elsewhere").symlink_to(outside)
    assert homes.remove(sandbox, nested.parent) == ""
    assert (outside / "one").is_dir()
    # So does a sandbox whose homes directory is itself a link.
    (sandbox / "homes" / "link").unlink()
    (sandbox / "homes").rmdir()
    (sandbox / "homes").symlink_to(outside)
    with pytest.raises(RuntimeError, match="refusing"):
        homes.remove(sandbox, sandbox / "homes" / "one")
    assert (outside / "one").is_dir()


@pytest.mark.parametrize("linked", [False, True])
def test_a_dashboard_log_goes_with_its_home_unless_tmp_is_a_link(
    sandbox: Path, tmp_path: Path, linked: bool
) -> None:
    logs = tmp_path.resolve() / "scratch-disk" if linked else sandbox / "tmp"
    logs.mkdir()
    if linked:
        (sandbox / "tmp").symlink_to(logs)
    log = logs / "dashboard-served-0-9119.log"
    log.touch()
    home = sandbox / "homes" / "served-0"
    home.mkdir()
    assert homes.remove(sandbox, home) == ""
    assert not home.exists()
    assert log.exists() is linked


def test_an_interrupted_deletion_is_finished_at_the_end_of_the_run(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In a full run the harness hooks have already named this test as the owner.
    monkeypatch.setattr(homes, "owner", "")
    monkeypatch.setattr(homes, "_locks", {})
    monkeypatch.setattr(homes, "_created", [])
    monkeypatch.delenv(homes.KEEP_ENV, raising=False)
    home = sandbox / "homes" / "large-0"
    home.mkdir()
    homes.record(sandbox, home)

    def interrupted(_path: Path) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr("shutil.rmtree", interrupted)
        with pytest.raises(KeyboardInterrupt):
            homes.release("")
    homes.settle()
    homes._locks[sandbox].close()
    assert not home.exists()


def test_a_copied_sandbox_starts_without_the_source_homes(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prep._write_manifest(sandbox, {"tag": prep.DEFAULT_TAG})
    (sandbox / "homes" / "old-0" / "installs").mkdir(parents=True)
    (sandbox / "hermes_home" / "plugins").mkdir(parents=True)
    # Only the sandbox's own directory of that name is left out.
    (sandbox / "src" / "homes").mkdir(parents=True)
    monkeypatch.setattr(prep, "_confirm", lambda _dest: None)
    monkeypatch.setattr(prep, "shutil_which", lambda _name: sys.executable)
    dest = sandbox.parent / "copy"
    prep.copy_sandbox(sandbox, dest)
    assert not (dest / "homes").exists()
    assert not (dest / "hermes_home").exists()
    assert (dest / "src" / "homes").is_dir()
