"""A person with Petasos 0.5.0 upgrades with the command they are given.

The old home is the real one: the plugin directory the 0.5.0 guide had people
copy, taken from the tag, and the 0.5.0 package from PyPI.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from petasos.hermes.invocation import RELEASED_COMMAND
from tests.hermes_host.client import fresh_home
from tests.hermes_host.marks import requires_hermes_sandbox
from tests.hermes_host.test_environment import _enforcing, _hermes, _run, _serve
from tests.hermes_host.test_released_install import (
    _ROOT,
    _assert_protected,
    _Release,
    _said,
)
from tests.hermes_host.test_released_install import release as release

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = requires_hermes_sandbox

_OLD_PLUGIN = "v0.5.0:docs/deployment/reference_plugin"
# The guide's list without the model packages, which are gigabytes and change
# nothing here. The range for petasos is the guide's.
_OLD_PROJECT = """\
[project]
name = "petasos-hermes-plugin"
version = "1.0.0"
requires-python = ">=3.11"
dependencies = ["petasos>=0.5.0", "pyyaml==6.0.3"]
"""
# The 0.5.0 wheel as PyPI serves it. The guide's range reaches every later
# release, so the old home is made from an index that has only this one, as
# PyPI did when a person followed the 0.5.0 guide.
_OLD_WHEEL = (
    "https://files.pythonhosted.org/packages/02/0f/"
    "37a328fc634dc6645a6159e7ab3fae84b2a2b9dd3ef52392fbbb2c6eb574/"
    "petasos-0.5.0-py3-none-any.whl"
    "#sha256=4e13d399f1e0502afa3e9ee9bc48fac6b2ef84e4520919d66fcc1471714d2e6f"
)
_OLD_SETTINGS = """\
petasos:
  enabled: true
  fail_mode: "closed"
  host_id: "my-agent"
  hash_key: "synthetic-never-sent"
  anonymize: true
  pii_entities: ["PERSON", "EMAIL_ADDRESS"]
  disabled_scanners: [presidio, prompt_guard, semgrep]
"""


@pytest.fixture
def then(petasos_wheel: Path, request: pytest.FixtureRequest) -> Iterator[dict[str, str]]:
    """What makes an install choose as it did while 0.5.0 was the newest release."""
    root = petasos_wheel / "tmp" / f"then-{request.node.name}"
    shutil.rmtree(root, ignore_errors=True)
    page = root / "simple" / "petasos"
    page.mkdir(parents=True)
    (page / "index.html").write_text(
        f'<!DOCTYPE html><html><body><a href="{_OLD_WHEEL}">petasos-0.5.0-py3-none-any.whl</a>'
        "</body></html>\n",
        encoding="utf-8",
    )
    index, server = _serve(root)
    try:
        # An extra index wins for the names it serves. PyPI has the rest.
        yield {"UV_EXTRA_INDEX_URL": index}
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.fixture
def old_home(petasos_wheel: Path, then: dict[str, str], request: pytest.FixtureRequest) -> Path:
    """A home where Petasos 0.5.0 is turned on and checks tool calls."""
    home = fresh_home(petasos_wheel, request.node.name)
    plugin = home / "plugins" / "petasos"
    plugin.mkdir(parents=True)
    for name in ("__init__.py", "plugin.yaml"):
        shown = subprocess.run(
            ["git", "show", f"{_OLD_PLUGIN}/{name}"], cwd=_ROOT, capture_output=True, check=False
        )
        assert shown.returncode == 0, "The v0.5.0 tag is missing. Run: git fetch --tags"
        (plugin / name).write_bytes(shown.stdout)
    (plugin / "pyproject.toml").write_text(_OLD_PROJECT, encoding="utf-8")
    (home / "config.yaml").write_text(_OLD_SETTINGS, encoding="utf-8")
    enabled = _hermes(petasos_wheel, home, ["plugins", "enable", "petasos"], extra_env=then)
    assert enabled.returncode == 0, _said(enabled)
    # With fail_mode closed and no models, 0.5.0 refuses the harmless call as well.
    state = _enforcing(petasos_wheel, home)
    assert state["error"] is None and state["version"] == "0.5.0" and state["block"], state
    return home


def _doctor(sandbox: Path, home: Path) -> dict[str, Any]:
    shown = _hermes(sandbox, home, ["petasos", "doctor", "--json"])
    report: dict[str, Any] = json.loads(shown.stdout)
    return report


@pytest.mark.parametrize(
    "steps",
    [
        [f"{RELEASED_COMMAND} --force"],
        ["hermes plugins remove petasos", RELEASED_COMMAND],
    ],
    ids=["over the old one", "the upgrade guide"],
)
def test_the_named_command_upgrades_and_the_old_settings_can_be_carried_over(
    petasos_wheel: Path, release: _Release, old_home: Path, steps: list[str]
) -> None:
    release.commit("release")
    for step in steps:
        upgraded = release.run(petasos_wheel, old_home, shlex.split(step))
        assert upgraded.returncode == 0, _said(upgraded)
    release.assert_source_of(old_home)
    _assert_protected(petasos_wheel, old_home, release.version)

    # The old settings are not in use yet, and doctor names the command.
    report = _doctor(petasos_wheel, old_home)
    old = next(row for row in report["checks"] if row["id"] == "old_settings")
    assert report["verdict"] == "protected_with_warnings"
    migrate = old["next_step"]
    assert migrate.endswith("petasos config migrate")

    shown = _run(petasos_wheel, old_home, ["bash", "-c", migrate])
    assert shown.returncode == 0, _said(shown)
    # The key is nowhere but in the section the person deletes at the end.
    refused = _run(petasos_wheel, old_home, ["bash", "-c", f"{migrate} --write"])
    assert refused.returncode == 2 and "Nothing was written" in refused.stdout, _said(refused)
    assert "set PETASOS_HASH_KEY" in refused.stdout, _said(refused)
    # Doctor says so too, until Hermes has the key.
    assert "old_secrets" in {row["id"] for row in _doctor(petasos_wheel, old_home)["checks"]}
    with (old_home / ".env").open("a", encoding="utf-8") as secrets:
        secrets.write("\nPETASOS_HASH_KEY=synthetic-never-sent\n")
    stored = _run(petasos_wheel, old_home, ["bash", "-c", f"{migrate} --write"])
    assert stored.returncode == 0, _said(stored)
    assert "synthetic-never-sent" not in _said(shown) + _said(refused) + _said(stored)
    # What has no place in the new settings is named, not dropped in silence.
    assert "host_id" in stored.stdout
    after = _doctor(petasos_wheel, old_home)
    assert not {"old_settings", "old_secrets"} & {row["id"] for row in after["checks"]}
    resolved = {row["path"]: row["value"] for row in after["detail"]["resolved"]}
    assert resolved["fail_mode"] == "closed"
    assert resolved["scanners.prompt_guard.enabled"] in (False, "off")
    # The old section stays for the person to delete, and doctor says so.
    assert "petasos:" in (old_home / "config.yaml").read_text(encoding="utf-8")
    assert any("not read any more" in text for text in after["suggestions"])


def test_an_old_plugin_given_the_new_package_says_so_and_names_the_fix(
    petasos_wheel: Path, release: _Release, old_home: Path
) -> None:
    """The 0.5.0 plugin accepts any later package, and turning it off and on fetches one."""
    release.commit("release")
    assert _hermes(petasos_wheel, old_home, ["plugins", "disable", "petasos"]).returncode == 0
    back = release.run(petasos_wheel, old_home, ["hermes", "plugins", "enable", "petasos"])
    assert back.returncode == 0, _said(back)
    assert (
        "cannot run code written for Petasos 0.5" in _enforcing(petasos_wheel, old_home)["error"]
    )

    started = _hermes(petasos_wheel, old_home, ["plugins", "doctor", "petasos"])
    said = " ".join((started.stdout + started.stderr).split())
    fix = re.search(r"Run (hermes plugins install .+?) and restart", said)
    assert fix is not None, said
    fixed = release.run(petasos_wheel, old_home, shlex.split(fix.group(1)))
    assert fixed.returncode == 0, _said(fixed)
    _assert_protected(petasos_wheel, old_home, release.version)


def test_a_second_old_profile_is_named_until_it_is_upgraded_too(
    petasos_wheel: Path, release: _Release, old_home: Path, then: dict[str, str]
) -> None:
    """Every profile runs one environment, so upgrading one stops the old entry in the rest."""
    release.commit("release")
    work = old_home / "profiles" / "work"
    created = _hermes(petasos_wheel, old_home, ["profile", "create", "work"])
    assert created.returncode == 0, _said(created)
    shutil.copytree(old_home / "plugins" / "petasos", work / "plugins" / "petasos")
    (work / "config.yaml").write_text(_OLD_SETTINGS, encoding="utf-8")
    turned = _hermes(
        petasos_wheel, old_home, ["-p", "work", "plugins", "enable", "petasos"], extra_env=then
    )
    assert turned.returncode == 0, _said(turned)
    assert _enforcing(petasos_wheel, work)["version"] == "0.5.0"

    upgraded = release.run(petasos_wheel, old_home, shlex.split(f"{RELEASED_COMMAND} --force"))
    assert upgraded.returncode == 0, _said(upgraded)
    _assert_protected(petasos_wheel, old_home, release.version)
    assert "Petasos 0.5" in _enforcing(petasos_wheel, work)["error"]
    # The guide has the person run doctor plainly, and that must not be an all-clear.
    plain = _hermes(petasos_wheel, old_home, ["petasos", "doctor"])
    assert "Profile work still has the plugin from Petasos 0.5" in plain.stdout
    assert plain.returncode == 1 and not plain.stdout.startswith("Protected. ")
    checks = _doctor(petasos_wheel, old_home)["checks"]
    assert "work" in next(row for row in checks if row["id"] == "profile_work")["next_step"]

    # Hermes checks a copy in a temporary home, and the command is still for work.
    checked = _hermes(petasos_wheel, old_home, ["-p", "work", "plugins", "doctor", "petasos"])
    said = " ".join((checked.stdout + checked.stderr).split())
    fix = re.search(r"Run (hermes -p work plugins install .+?) and restart", said)
    assert fix is not None, said
    fixed = release.run(petasos_wheel, old_home, shlex.split(fix.group(1)))
    assert fixed.returncode == 0, _said(fixed)
    _assert_protected(petasos_wheel, work, release.version)
    checks = _doctor(petasos_wheel, old_home)["checks"]
    assert all(row["id"] != "profile_work" for row in checks)
