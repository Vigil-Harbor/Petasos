"""The steps in docs/usage/upgrading.md, run against a home that still has Petasos 0.5."""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from tests.hermes_host.client import untouched_home
from tests.hermes_host.marks import requires_hermes_sandbox
from tests.hermes_host.test_environment import _hermes, _process, _project_wheel, _serve_wheel

if TYPE_CHECKING:
    import pytest

pytestmark = requires_hermes_sandbox

_ROOT = Path(__file__).resolve().parents[2]
_GUIDE = _ROOT / "docs" / "usage" / "upgrading.md"
_PUBLISHED = "https://github.com/Vigil-Harbor/Petasos.git"
# What a 0.5 user has: a hand-copied plugin folder and a flat section, stricter than the defaults.
_OLD_CONFIG = """\
plugins:
  enabled:
    - petasos
petasos:
  enabled: true
  profile_name: code_generation
  fail_mode: closed
  disabled_scanners: [llm_guard, llama_firewall]
  tier1_threshold: 12.0
"""
# A new Hermes process, asked about one harmless call and one that would turn Petasos off.
_PROBE = """\
import json
import hermes_cli.main
from hermes_cli.plugins import get_plugin_manager, _dispatch_pre_tool_call_hooks
get_plugin_manager().discover_and_load()
def ask(call, tool, args):
    return _dispatch_pre_tool_call_hooks(
        tool, args, task_id="task-1", session_id="session-1", tool_call_id=call,
        turn_id="turn-1", api_request_id="api-1", conversation_id="conv-1",
    )[0]
print(json.dumps({
    "read": ask("call-1", "read_file", {"path": "notes.txt"}),
    "switch_off": ask("call-2", "terminal", {"command": "hermes plugins disable petasos"}),
}))
"""


def _guide_commands() -> list[list[str]]:
    """The Hermes commands of the guide, in the order a reader runs them."""
    blocks = re.findall(
        r"^ *```bash\n(.*?)^ *```", _GUIDE.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL
    )
    return [shlex.split(line)[1:] for block in blocks for line in block.splitlines() if line]


def _plugin_repository(root: Path) -> str:
    """This checkout's plugin folder as a repository Hermes can clone."""
    shutil.copytree(_ROOT / "hermes-plugin", root / "hermes-plugin")
    identity = ["-c", "user.email=petasos@example.com", "-c", "user.name=Petasos"]
    for args in (["init"], ["add", "hermes-plugin"], [*identity, "commit", "-m", "plugin"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return f"file://{root}"


def test_the_upgrade_guide_carries_a_0_5_profile_over(
    petasos_wheel: Path, request: pytest.FixtureRequest
) -> None:
    """Following the page leaves a protected profile that kept its own stricter settings."""
    home = untouched_home(petasos_wheel, request.node.name)
    old = home / "plugins" / "petasos"
    old.mkdir(parents=True)
    (old / "plugin.yaml").write_text("name: petasos\nversion: 1.0.0\n", encoding="utf-8")
    (old / "__init__.py").write_text("def register(ctx):\n    return None\n", encoding="utf-8")
    config = home / "config.yaml"
    config.write_text(_OLD_CONFIG, encoding="utf-8")

    scratch = petasos_wheel / "tmp" / f"upgrade-{home.name}"
    repository = _plugin_repository(scratch / "repo")
    url, server = _serve_wheel(scratch / "index", "petasos", _project_wheel(petasos_wheel))
    env = {"UV_EXTRA_INDEX_URL": url, "UV_INDEX_STRATEGY": "first-index"}
    commands = _guide_commands()
    install = next(args for args in commands if args[:2] == ["plugins", "install"])
    local = [arg.replace(_PUBLISHED, repository) for arg in install]
    assert local != install
    try:
        # The guide's reason for removing first: Hermes will not install over the old folder.
        refused = _hermes(petasos_wheel, home, local, extra_env=env)
        assert refused.returncode != 0, refused.stdout[-1500:]
        for args in commands[:-1]:
            ran = _hermes(petasos_wheel, home, local if args is install else args, extra_env=env)
            assert ran.returncode == 0, f"{args}\n{ran.stdout[-2500:]}{ran.stderr[-2500:]}"
        # Step 5, done by hand in the guide.
        document = yaml.safe_load(config.read_text(encoding="utf-8"))
        del document["petasos"]
        config.write_text(yaml.safe_dump(document), encoding="utf-8")
        checked = _hermes(petasos_wheel, home, commands[-1], extra_env=env)
        assert checked.returncode == 0, checked.stdout[-3000:]
        settings = document["plugins"]["entries"]["petasos"]["settings"]
        assert settings["role"] == "coding"
        assert settings["overrides"] == {"fail_mode": "closed", "escalation": {"tier1": 12.0}}
        answers = _process(petasos_wheel, home, _PROBE)
        assert answers["read"] is None
        assert "Petasos" in (answers["switch_off"] or ""), answers
    finally:
        server.terminate()
        server.wait(timeout=10)
