"""Per-test Hermes homes inside one prepared sandbox."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.hermes_host import homes
from tests.hermes_host.client import (
    PETASOS_HARNESS,
    Sandbox,
    call,
    fresh_home,
    invoke,
    reap,
    sandbox_path,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

_ROOT = Path(__file__).resolve().parents[2]


def _module(item: pytest.Item) -> str:
    module = item.getparent(pytest.Module)
    return module.nodeid if module else ""


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(request: pytest.FixtureRequest) -> Generator[None, object, object]:
    """A home a fixture makes belongs to the test or module the fixture lives for."""
    previous, homes.owner = homes.owner, request.node.nodeid
    try:
        return (yield)
    finally:
        homes.owner = previous


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.failed:
        homes.failed.update((item.nodeid, _module(item)))
    return report


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, object, object]:
    """Remove a passing test's homes once its fixtures, and any module's, are torn down."""
    homes.owner = item.nodeid
    try:
        result = yield
    except BaseException:  # interrupted: no report says the test failed
        homes.failed.update((item.nodeid, _module(item)))
        raise
    finally:
        homes.owner = ""
    homes.release(item.nodeid)
    if nextitem is None or _module(nextitem) != _module(item):
        homes.release(_module(item))
    return result


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish() -> None:
    """A run that stopped early (``-x``, an interrupt) still has homes to settle."""
    homes.settle()


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    if homes.notes:
        terminalreporter.section("Hermes homes")
        for note in homes.notes:
            terminalreporter.write_line(note)


@pytest.fixture(scope="session")
def hermes_sandbox() -> Path:
    path = sandbox_path()
    if not (path / "bin" / "with-sandbox").is_file():
        pytest.fail(f"PETASOS_HERMES_SANDBOX={path} has no bin/with-sandbox")
    if not (path / "venv" / "bin" / "python").is_file():
        pytest.fail(f"PETASOS_HERMES_SANDBOX={path} has no venv")
    homes.prune(path)
    return path


@pytest.fixture(scope="session", autouse=True)
def _stop_sandbox_processes() -> Iterator[None]:
    """Stop any Hermes process a test started, including after a failed run."""
    yield
    raw = os.environ.get("PETASOS_HERMES_SANDBOX", "")
    if not raw:
        return
    gateways = homes.stop_gateways(Path(raw).resolve(), homes.made)
    still = reap(Path(raw))
    if gateways:
        pytest.fail(f"a test started a Hermes gateway; stopped {gateways}")
    if still:
        pytest.fail(f"Hermes processes still running: {still}")


@pytest.fixture(scope="session")
def standin_wheel(hermes_sandbox: Path) -> Path:
    """The stand-in wheel, installed once into the sandbox interpreter."""
    result = invoke(hermes_sandbox, {"action": "install_standin_wheel"}, timeout=240)
    if not result.get("ok"):
        pytest.fail(f"install_standin_wheel failed: {result}")
    return hermes_sandbox


@pytest.fixture
def standin(standin_wheel: Path, request: pytest.FixtureRequest) -> Sandbox:
    """A fresh home with both stand-in plugins enabled."""
    home = fresh_home(standin_wheel, request.node.name)
    result = invoke(standin_wheel, {"action": "prepare_standin_home"}, home=home)
    if not result.get("ok"):
        pytest.fail(f"prepare_standin_home failed: {result}")
    return Sandbox(standin_wheel, home)


@pytest.fixture(scope="session")
def petasos_wheel(hermes_sandbox: Path) -> Path:
    """This worktree's wheel, installed once into the sandbox interpreter."""
    result = invoke(
        hermes_sandbox,
        {"action": "install_wheel", "worktree": str(_ROOT)},
        harness=PETASOS_HARNESS,
        timeout=240,
    )
    if not result.get("ok"):
        pytest.fail(f"install_wheel failed: {result}")
    return hermes_sandbox


@pytest.fixture
def installed(petasos_wheel: Path, request: pytest.FixtureRequest) -> Sandbox:
    """A fresh home with a Petasos plugin directory enabled and the wheel in place.

    ``PETASOS_HERMES_PLUGIN=petasos-sdk`` runs a test against the directory for
    Hermes's plugin SDK instead.
    """
    home = fresh_home(petasos_wheel, request.node.name)
    box = Sandbox(petasos_wheel, home)
    result = call(
        box,
        {
            "action": "install_home",
            "worktree": str(_ROOT),
            "plugin": os.environ.get("PETASOS_HERMES_PLUGIN", "petasos"),
        },
        harness=PETASOS_HARNESS,
        timeout=180,
    )
    if not result.get("ok"):
        pytest.fail(f"install_home failed: {result}")
    return box
