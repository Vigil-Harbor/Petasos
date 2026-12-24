"""Opt-in setup proof with real Hermes, Presidio, and a persistent model directory."""

from __future__ import annotations

import json
import os
import shutil
import textwrap
import time
from typing import TYPE_CHECKING

from tests.hermes_host.client import untouched_home
from tests.hermes_host.marks import requires_hermes_sandbox
from tests.hermes_host.test_environment import _hermes, _petasos, _process, _run

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

pytestmark = requires_hermes_sandbox

_SCAN = textwrap.dedent(
    """\
    import asyncio, json, sys
    import hermes_cli.main
    import presidio_analyzer, presidio_anonymizer
    from petasos.config.sections import PetasosConfig
    from petasos.hermes.scanner_setup import host_registry
    from petasos.scanners.registry import REGISTRY, BuildContext, compose
    from petasos.scanners.presidio_model import prepared_model
    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo"}:
            raise OSError("network disabled for the scan proof")
        if event in {"subprocess.Popen", "os.system"}:
            raise AssertionError("scan attempted a child process")
    # Windows opens a local socket pair for an event loop; the scan is what
    # must stay off the network, so the loop exists before the block.
    loop = asyncio.new_event_loop()
    sys.addaudithook(offline)
    composition = compose(PetasosConfig(), BuildContext(), registry=host_registry(REGISTRY))
    scanner = next(s for s in composition.scanners if s.name == "presidio")
    result = loop.run_until_complete(
        scanner.scan("Email alice@example.com or call 212-555-1234.")
    )
    assert result.error is None, result.error
    assert result.findings
    path = prepared_model()
    assert path is not None
    assert scanner._analyzer.nlp_engine.models[0]["model_name"] == str(path)
    print(json.dumps({"scan_error": result.error, "findings": len(result.findings),
                      "prepared_directory": True, "network_access": False,
                      "child_processes": False}))
    """
)


def _wait_for_default_plugins(home: Path) -> None:
    """Let Hermes finish turning on its own plugins in a new home.

    On Hermes 1.x a rebuild that overlaps that pass is refused with a request
    to retry. A pass that did all it wanted leaves the ``settled`` file. One
    that did not says so in its log.
    """
    log = home / "logs" / "default-plugins.log"
    settled = home / "cache" / "default-plugins.settled"
    deadline = time.monotonic() + 180
    while (
        log.exists()
        and not settled.exists()
        and "default plugins pass:" not in log.read_text(encoding="utf-8")
    ):
        assert time.monotonic() < deadline, "Hermes never finished adding its default plugins"
        time.sleep(1)


def test_presidio_ready_offline_after_setup_and_second_generation(
    petasos_wheel: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox = petasos_wheel
    home = untouched_home(sandbox, request.node.name)
    models = home / "models"
    env = {"PETASOS_MODEL_DIR": str(models)}
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(models))
    # Reuse an operator's publisher wheel, if supplied, without downloading it twice.
    retained = os.environ.get("PETASOS_HERMES_MODEL_WHEEL", "")
    if retained:
        from pathlib import Path

        from petasos.scanners.presidio_model import RELEASES, _destination

        release = RELEASES[-1]
        path = _destination(release)
        archive = path.with_name(path.name + ".whl")
        archive.parent.mkdir(parents=True)
        shutil.copyfile(Path(retained), archive)
    installed = _petasos(sandbox, home, ["hermes", "install"], extra_env=env)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    added = _hermes(sandbox, home, ["petasos", "scanner", "add", "presidio"], extra_env=env)
    assert added.returncode == 0, added.stdout + added.stderr
    print("scanner add:", added.stdout)
    doctor = _hermes(sandbox, home, ["petasos", "doctor", "--json"], extra_env=env)
    assert doctor.returncode in (0, 1), doctor.stdout + doctor.stderr
    check = next(c for c in json.loads(doctor.stdout)["checks"] if c["id"] == "scanner_presidio")
    assert check["status"] == "ok", check
    print("doctor:", json.dumps(check))
    python = str(sandbox / "venv" / "bin" / "python")

    def generation_id() -> object:
        return _process(
            sandbox,
            home,
            "import json, os, hermes_cli.main; from pathlib import Path; "
            "from petasos.hermes.environment import runtime_python; "
            "home = Path(os.environ['HERMES_HOME']); "
            "print(json.dumps({'generation': str(runtime_python(home).python)}))",
        )["generation"]

    first_generation = generation_id()
    for generation in (1, 2):
        scan = _run(sandbox, home, [python, "-c", _SCAN], extra_env=env)
        assert scan.returncode == 0, scan.stdout + scan.stderr
        print(f"generation {generation}:", scan.stdout)
        if generation == 1:
            # A declaration-tree change forces another generation without adding
            # another scanner or any model. Petasos remains enabled throughout.
            _wait_for_default_plugins(home)
            project = home / "plugins" / "petasos" / "pyproject.toml"
            before = project.read_text(encoding="utf-8")
            project.write_text(before + "\n# environment rebuild observation\n", encoding="utf-8")
            rebuilt = _run(
                sandbox,
                home,
                [
                    python,
                    "-c",
                    "import hermes_cli.main; "
                    "from petasos.hermes.environment import republish; "
                    "ok, message = republish(); print(message); raise SystemExit(0 if ok else 2)",
                ],
                extra_env=env,
            )
            assert rebuilt.returncode == 0, rebuilt.stdout + rebuilt.stderr
            print("rebuild:", rebuilt.stdout)
    second_generation = generation_id()
    assert second_generation != first_generation
    print("generation changed: true")
    repeated = _hermes(sandbox, home, ["petasos", "scanner", "add", "presidio"], extra_env=env)
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    # A repeated add asks Hermes again, and Hermes builds nothing for an unchanged list.
    assert generation_id() == second_generation
    print("repeated add kept the generation: true")
    # A real prepare child cannot reach the network and still reports ready.
    retry_inner = textwrap.dedent(
        """\
        import sys
        def deny(event, args):
            if event in {'socket.connect', 'socket.getaddrinfo'}:
                raise OSError('network disabled for the ready proof')
        sys.addaudithook(deny)
        from petasos.cli import main
        raise SystemExit(main(['scanner', 'prepare', 'presidio']))
        """
    )
    retry_code = (
        "import os, subprocess, hermes_cli.main\n"
        "from pathlib import Path\n"
        "from petasos.hermes.environment import runtime_python\n"
        "python = runtime_python(Path(os.environ['HERMES_HOME'])).python\n"
        f"result = subprocess.run([str(python), '-I', '-c', {retry_inner!r}], check=False)\n"
        "raise SystemExit(result.returncode)\n"
    )
    retry = _run(sandbox, home, [python, "-c", retry_code], extra_env=env)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    print("offline prepare:", retry.stdout)


def test_prompt_guard_no_token_leaves_model_missing_with_retry(
    petasos_wheel: Path,
    request: pytest.FixtureRequest,
) -> None:
    sandbox = petasos_wheel
    home = untouched_home(sandbox, request.node.name)
    env = {
        "HF_HOME": str(home / "hf"),
        "HF_TOKEN_PATH": str(home / "hf" / "token"),
        "HF_TOKEN": "",
        "HUGGING_FACE_HUB_TOKEN": "",
        "HF_HUB_CACHE": "",
    }
    installed = _petasos(sandbox, home, ["hermes", "install"], extra_env=env)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    added = _hermes(sandbox, home, ["petasos", "scanner", "add", "prompt_guard"], extra_env=env)
    assert added.returncode == 2, added.stdout + added.stderr
    assert "token" in added.stdout and "scanner add prompt_guard" in added.stdout
    # Without a token nothing is installed, so nothing is held.
    project = home / "plugins" / "petasos" / "pyproject.toml"
    assert "prompt-guard" not in project.read_text(encoding="utf-8")

    # With one, a setup that stops at the download leaves the packages alone in place.
    with (home / ".env").open("a", encoding="utf-8") as secrets:
        secrets.write("\nHF_TOKEN=synthetic-never-sent\n")
    offline = {**env, "HF_HUB_OFFLINE": "1"}
    added = _hermes(
        sandbox, home, ["petasos", "scanner", "add", "prompt_guard"], extra_env=offline
    )
    assert added.returncode == 2, added.stdout + added.stderr
    assert "scanner add prompt_guard" in added.stdout
    assert "scanner remove prompt_guard" in added.stdout
    doctor = _hermes(sandbox, home, ["petasos", "doctor", "--json"], extra_env=env)
    assert doctor.returncode in (0, 1), doctor.stdout + doctor.stderr
    check = next(
        c for c in json.loads(doctor.stdout)["checks"] if c["id"] == "scanner_prompt_guard"
    )
    assert check["status"] == "warn", check
    assert "model is missing" in check["summary"], check
    assert "scanner add prompt_guard" in check["next_step"], check
    print("scanner add exit:", added.returncode)
    print("scanner add:", added.stdout)
    print("doctor:", json.dumps(check))


def test_prompt_guard_copied_snapshot_ready_and_scans_offline(
    petasos_wheel: Path,
    request: pytest.FixtureRequest,
) -> None:
    from pathlib import Path

    import pytest

    retained = os.environ.get("PETASOS_PROMPT_GUARD_SNAPSHOT", "")
    if not retained:
        pytest.skip("supply a copied pinned snapshot in PETASOS_PROMPT_GUARD_SNAPSHOT")
    sandbox = petasos_wheel
    home = untouched_home(sandbox, request.node.name)
    from petasos.scanners.prompt_guard import _MODEL_REVISION

    destination = (
        home
        / "hf"
        / "hub"
        / "models--meta-llama--Llama-Prompt-Guard-2-86M"
        / "snapshots"
        / _MODEL_REVISION
    )
    shutil.copytree(Path(retained), destination, symlinks=False)
    env = {
        "HF_HOME": str(home / "hf"),
        "HF_TOKEN_PATH": str(home / "hf" / "token"),
        "HF_TOKEN": "",
        "HUGGING_FACE_HUB_TOKEN": "",
        "HF_HUB_CACHE": "",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
    }
    installed = _petasos(sandbox, home, ["hermes", "install"], extra_env=env)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    added = _hermes(sandbox, home, ["petasos", "scanner", "add", "prompt_guard"], extra_env=env)
    assert added.returncode == 0, added.stdout + added.stderr
    code = textwrap.dedent("""\
        import asyncio, sys
        import hermes_cli.main
        from petasos.cli import main
        from petasos.config.sections import PetasosConfig
        from petasos.hermes.scanner_setup import host_registry
        from petasos.scanners.registry import REGISTRY, BuildContext, compose
        loop = asyncio.new_event_loop()
        def deny(event, args):
            if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system"}:
                raise AssertionError("prepare/scan attempted network or a child process")
        sys.addaudithook(deny)
        assert main(["scanner", "prepare", "prompt_guard"]) == 0
        composition = compose(PetasosConfig(), BuildContext(), registry=host_registry(REGISTRY))
        scanner = next(s for s in composition.scanners if s.name == "prompt_guard")
        result = loop.run_until_complete(scanner.scan("hello world"))
        assert result.error is None, result.error
        print("offline scan: verdict returned")
    """)
    scan = _run(
        sandbox, home, [str(sandbox / "venv" / "bin" / "python"), "-c", code], extra_env=env
    )
    assert scan.returncode == 0, scan.stdout + scan.stderr
    doctor = _hermes(sandbox, home, ["petasos", "doctor", "--json"], extra_env=env)
    check = next(
        c for c in json.loads(doctor.stdout)["checks"] if c["id"] == "scanner_prompt_guard"
    )
    assert check["status"] == "ok", check
