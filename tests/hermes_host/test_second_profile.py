"""A second Hermes profile, protected by the development install."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.hermes_host.client import fresh_home
from tests.hermes_host.marks import requires_hermes_sandbox
from tests.hermes_host.test_environment import (
    _enforcing,
    _hermes,
    _petasos,
    _process,
    _run,
    _second_wheel,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = requires_hermes_sandbox

_BUILD = (
    "import json, hermes_cli.main, petasos\n"
    "print(json.dumps({'build': getattr(petasos, 'PET265_BUILD', None)}))\n"
)
_REBUILD = (
    "import json, hermes_cli.main\n"
    "from petasos.hermes.environment import republish\n"
    "ok, text = republish()\n"
    "print(json.dumps({'ok': ok, 'text': text}))\n"
)


@contextmanager
def _hermes_alone(sandbox: Path, home: Path) -> Iterator[None]:
    """Take this checkout's package out of Hermes's own Python, where only the harness puts it.

    A home with no environment of its own runs that Python, and would find it there.
    """
    python = str(sandbox / "venv" / "bin" / "python")
    wheel = next((sandbox / "dist" / "petasos").glob("petasos-*.whl"))
    removed = _run(sandbox, home, ["uv", "pip", "uninstall", "--python", python, "petasos"])
    try:
        assert removed.returncode == 0, removed.stderr
        yield
    finally:
        restored = _run(sandbox, home, ["uv", "pip", "install", "--python", python, str(wheel)])
        assert restored.returncode == 0, restored.stderr


def test_a_second_profile_is_protected_and_both_move_to_a_new_build(
    petasos_wheel: Path, request: pytest.FixtureRequest
) -> None:
    """Hermes gives every profile of a home one environment, so one build."""
    home = fresh_home(petasos_wheel, request.node.name)
    coder = home / "profiles" / "coder"
    first = _petasos(petasos_wheel, home, ["hermes", "install", "--home", str(home)])
    assert first.returncode == 0, first.stdout[-3000:] + first.stderr[-3000:]
    created = _hermes(petasos_wheel, home, ["profile", "create", "coder"])
    assert created.returncode == 0, created.stdout + created.stderr
    named = ["hermes", "install", "--home", str(home), "--profile", "coder"]
    second = _petasos(petasos_wheel, home, named)
    assert second.returncode == 0, second.stdout[-3000:] + second.stderr[-3000:]
    for each in (home, coder):
        state = _enforcing(petasos_wheel, each)
        assert state["error"] is None and state["block"] and state["clean"] is None, state

    # Hermes takes the flag off the command line before Petasos sees it.
    flagged = ["petasos", "doctor", "--json", "--home", str(home), "--profile", "coder"]
    assert json.loads(_hermes(petasos_wheel, home, flagged).stdout)["home"] == str(coder)

    python = str(petasos_wheel / "venv" / "bin" / "python")
    reinstall = ["uv", "pip", "install", "--python", python, "--reinstall"]
    original = next((petasos_wheel / "dist" / "petasos").glob("petasos-*.whl"))
    changed = _second_wheel(petasos_wheel, home)
    try:
        updated = _run(petasos_wheel, home, [*reinstall, str(changed)])
        assert updated.returncode == 0, updated.stderr
        moved = _petasos(petasos_wheel, home, named)
        assert moved.returncode == 0, moved.stdout[-3000:] + moved.stderr[-3000:]
        for each in (home, coder):
            assert _process(petasos_wheel, each, _BUILD) == {"build": "second"}
            state = _enforcing(petasos_wheel, each)
            assert state["error"] is None and state["block"] and state["clean"] is None, state
    finally:
        restored = _run(petasos_wheel, home, [*reinstall, str(original)])
        assert restored.returncode == 0, restored.stderr


@pytest.mark.parametrize("sees_hermes", [True, False], ids=["hermes-python", "own-python"])
def test_a_profile_moved_to_another_hermes_says_how_to_get_its_build_back(
    petasos_wheel: Path, request: pytest.FixtureRequest, sees_hermes: bool
) -> None:
    """The build stays with the Hermes it was installed in; the archive does not hold it."""
    old = fresh_home(petasos_wheel, request.node.name)
    created = _hermes(petasos_wheel, old, ["profile", "create", "coder"])
    assert created.returncode == 0, created.stdout + created.stderr
    named = ["hermes", "install", "--home", str(old), "--profile", "coder"]
    installed = _petasos(petasos_wheel, old, named)
    assert installed.returncode == 0, installed.stdout[-3000:] + installed.stderr[-3000:]
    archive = petasos_wheel / "tmp" / f"{old.name}.tar.gz"
    exported = _hermes(petasos_wheel, old, ["profile", "export", "coder", "-o", str(archive)])
    assert exported.returncode == 0, exported.stdout + exported.stderr
    shutil.rmtree(old / "petasos-wheels")

    new = fresh_home(petasos_wheel, f"{request.node.name}-new")
    imported = _hermes(petasos_wheel, new, ["profile", "import", str(archive)])
    archive.unlink()
    assert imported.returncode == 0, imported.stdout + imported.stderr
    coder = new / "profiles" / "coder"
    with _hermes_alone(petasos_wheel, new):
        doctor = _hermes(petasos_wheel, coder, ["petasos", "doctor"])
    fix = re.search(r"Run petasos (hermes install --home \S+) and restart", doctor.stdout)
    assert doctor.returncode == 2 and fix is not None, doctor.stdout + doctor.stderr
    if sees_hermes:
        fixed = _petasos(petasos_wheel, new, shlex.split(fix.group(1)))
        assert fixed.returncode == 0, fixed.stdout[-3000:] + fixed.stderr[-3000:]
    else:
        # A checkout's own Python cannot ask Hermes to build, so it says what is left.
        # With no packages at all (-S) it cannot read Hermes's config either.
        # The wrapper drops PYTHONPATH, so it is set behind it.
        source = f"PYTHONPATH={Path(__file__).resolve().parents[2]}"
        checkout = ["env", source, sys.executable, "-S", "-m", "petasos"]
        fixed = _run(petasos_wheel, new, [*checkout, *shlex.split(fix.group(1))])
        assert fixed.returncode != 0, fixed.stdout[-3000:] + fixed.stderr[-3000:]
        left = fixed.stdout.rstrip().splitlines()[-1]
        assert left.startswith("Next: "), fixed.stdout[-3000:]
    with _hermes_alone(petasos_wheel, new):
        if not sees_hermes:
            step = _run(petasos_wheel, new, ["bash", "-c", left.removeprefix("Next: ")])
            assert step.returncode == 0, step.stdout[-3000:] + step.stderr[-3000:]
        state = _enforcing(petasos_wheel, coder)
        after = _hermes(petasos_wheel, coder, ["petasos", "doctor"])
    assert state["error"] is None and state["block"] and state["clean"] is None, state
    assert after.returncode == 0 and after.stdout.startswith("Protected."), after.stdout


def test_a_profile_linked_from_another_home_stops_a_development_install(
    petasos_wheel: Path, request: pytest.FixtureRequest
) -> None:
    """Hermes takes one Petasos wheel for all it lists, and the other home names its own."""
    home = fresh_home(petasos_wheel, request.node.name)
    other = fresh_home(petasos_wheel, f"{request.node.name}-other")
    created = _hermes(petasos_wheel, other, ["profile", "create", "dev"])
    assert created.returncode == 0, created.stdout + created.stderr
    for args in (["--home", str(other), "--profile", "dev"], ["--home", str(home)]):
        installed = _petasos(petasos_wheel, home, ["hermes", "install", *args])
        assert installed.returncode == 0, installed.stdout[-3000:] + installed.stderr[-3000:]
    link = home / "profiles" / "dev"
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(other / "profiles" / "dev", target_is_directory=True)

    # What the install would run into, had it gone on.
    rebuilt = _process(petasos_wheel, home, _REBUILD)
    assert rebuilt["ok"] is False, rebuilt

    refused = _petasos(petasos_wheel, home, ["hermes", "install", "--home", str(home)])
    assert refused.returncode == 2, refused.stdout + refused.stderr
    assert refused.stdout.startswith("Nothing was written.") and str(link) in refused.stdout
    for each in (home, other / "profiles" / "dev"):
        state = _enforcing(petasos_wheel, each)
        assert state["error"] is None and state["block"] and state["clean"] is None, state

    # The command it gives is for the other home. This one waits for the person.
    there = re.search(r"instead, run: (.+)", refused.stdout)
    assert there is not None and "remove" not in refused.stdout.lower(), refused.stdout
    done = _run(petasos_wheel, home, ["bash", "-c", there.group(1)])
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    link.unlink()
    again = f"petasos hermes install --home {shlex.quote(home.as_posix())}"
    done = _run(petasos_wheel, home, ["bash", "-c", again])
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert _process(petasos_wheel, home, _REBUILD)["ok"] is True
