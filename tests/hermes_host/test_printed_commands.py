"""What Petasos prints is pasted into a shell, and it stays in the home it was given."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import pytest

from tests.hermes_host.client import fresh_home
from tests.hermes_host.marks import requires_hermes_sandbox
from tests.hermes_host.test_environment import _hermes, _petasos, _run

if TYPE_CHECKING:
    import subprocess
    from pathlib import Path

pytestmark = requires_hermes_sandbox

_ON = "plugins:\n  enabled: [petasos]\n"


@pytest.fixture(scope="module")
def root(petasos_wheel: Path) -> Path:
    """A home whose profile ``work`` has Petasos, and whose default profile has not."""
    home = fresh_home(petasos_wheel, "printed-commands")
    created = _hermes(petasos_wheel, home, ["profile", "create", "work"])
    assert created.returncode == 0, created.stdout + created.stderr
    named = ["hermes", "install", "--home", str(home), "--profile", "work"]
    installed = _petasos(petasos_wheel, home, named)
    assert installed.returncode == 0, installed.stdout[-3000:] + installed.stderr[-3000:]
    return home


def _written(config: Path) -> str:
    """The config as written, without the record Hermes 1.x adds of its own default plugins.

    Only that entry and its indented lines are left out. The rest is compared whole.
    """
    record = r"(?m)^_default_plugins_installed:[^\n]*\n(?:[ \t]+[^\n]*\n)*"
    return re.sub(record, "", config.read_text(encoding="utf-8"))


def _paste(sandbox: Path, root: Path, line: str) -> subprocess.CompletedProcess[str]:
    return _run(sandbox, root, ["bash", "-c", line])


def _next(done: subprocess.CompletedProcess[str]) -> str:
    found = re.findall(r"(?m)^Next: (.+)$", done.stdout)
    assert found, done.stdout + done.stderr
    return str(found[-1])


def _report(sandbox: Path, root: Path, args: list[str]) -> dict[str, Any]:
    shown = _hermes(sandbox, root, [*args, "--json"])
    assert shown.stdout.startswith("{"), shown.stdout + shown.stderr
    report: dict[str, Any] = json.loads(shown.stdout)
    return report


def test_a_command_from_one_profile_works_where_another_is_the_default(
    petasos_wheel: Path, root: Path
) -> None:
    work = root / "profiles" / "work"
    # Hermes has no petasos command in the default profile, and --home comes too late.
    late = _hermes(petasos_wheel, root, ["petasos", "doctor", "--home", str(work)])
    assert late.returncode != 0 and "Home:" not in late.stdout

    elsewhere = fresh_home(petasos_wheel, "printed-commands-copy") / "profiles" / "coder"
    elsewhere.mkdir(parents=True)
    (elsewhere / "config.yaml").write_text(_ON, encoding="utf-8")
    start = ["-p", "work", "petasos", "doctor"]
    for asked, home in (([], work), (["--home", str(elsewhere)], elsewhere)):
        first = _hermes(petasos_wheel, root, [*start, *asked])
        printed = first.stdout.rpartition("To see every check, run ")[2].strip()
        again = _paste(petasos_wheel, root, printed)
        assert f"Home: {home} " in again.stdout, printed + again.stdout + again.stderr
        assert again.returncode == first.returncode


def test_a_command_for_later_works_after_a_move_to_a_profile_without_petasos(
    petasos_wheel: Path, root: Path
) -> None:
    import fcntl  # Windows has none, and still collects this file.

    remove = ["-p", "work", "petasos", "scanner", "remove", "presidio"]
    with (root / "petasos-scanners.lock").open("a+") as other_change:
        fcntl.flock(other_change, fcntl.LOCK_EX)
        busy = _hermes(petasos_wheel, root, remove)
    assert busy.returncode == 2, busy.stdout + busy.stderr
    later = busy.stdout.rstrip().rpartition("then run ")[2]
    assert "petasos scanner remove presidio" in later, busy.stdout
    # The default profile, where this shell is now, has no Petasos.
    done = _paste(petasos_wheel, root, later)
    assert done.returncode == 0, later + done.stdout + done.stderr


def test_nothing_is_written_through_a_profile_linked_out_of_the_named_home(
    petasos_wheel: Path, root: Path
) -> None:
    plugin = root / "profiles" / "work" / "plugins" / "petasos"
    manifest = plugin / "plugin.yaml"
    copy = fresh_home(petasos_wheel, "printed-commands-link")
    (copy / "profiles").mkdir()
    (copy / "profiles" / "work").symlink_to(root / "profiles" / "work")
    before = manifest.read_bytes()
    manifest.write_bytes(before + b"# mine\n")
    try:
        asked = ["petasos", "install", "--home", str(copy), "--profile", "work"]
        refused = _hermes(petasos_wheel, root, asked)
        assert refused.returncode == 2, refused.stdout + refused.stderr
        assert "outside that home" in refused.stderr
        assert manifest.read_bytes() == before + b"# mine\n"
        assert not (copy / "petasos-wheels").exists()
    finally:
        manifest.write_bytes(before)


def test_old_settings_are_offered_until_they_are_all_carried_over(
    petasos_wheel: Path, root: Path
) -> None:
    config = root / "profiles" / "work" / "config.yaml"
    old = "petasos:\n  fail_mode: closed\n  tier2_threshold: 60\n  tier3_threshold: 70\n"
    config.write_text(_ON + old, encoding="utf-8")
    petasos = ["-p", "work", "petasos"]
    one = ["config", "set", "scanners.timeout_seconds", "5"]
    stored = _hermes(petasos_wheel, root, [*petasos, *one])
    assert stored.returncode == 0, stored.stdout + stored.stderr
    report = _report(petasos_wheel, root, [*petasos, "doctor"])
    left = next(row for row in report["checks"] if row["id"] == "old_settings")
    assert "fail_mode" in left["meaning"]

    # 60 does not fit until the third tier has moved, so the step moves both.
    hint = _hermes(petasos_wheel, root, [*petasos, "config", "set", "tier2_threshold", "60"])
    assert hint.returncode == 2
    assert _next(hint) == left["next_step"]
    moved = _paste(petasos_wheel, root, f"{_next(hint)} --write")
    assert moved.returncode == 0, moved.stdout + moved.stderr
    report = _report(petasos_wheel, root, [*petasos, "doctor"])
    assert all(row["id"] != "old_settings" for row in report["checks"])
    values = {row["path"]: row["value"] for row in report["detail"]["resolved"]}
    assert values["fail_mode"] == "closed" and values["escalation.tier2"] == 60
    assert values["scanners.timeout_seconds"] == 5


def test_a_migration_beside_an_administrator_s_setting_stores_all_or_nothing(
    petasos_wheel: Path, root: Path
) -> None:
    config = root / "profiles" / "work" / "config.yaml"
    managed = fresh_home(petasos_wheel, "printed-commands-managed")
    (managed / "config.yaml").write_text(
        "plugins:\n  entries:\n    petasos:\n      settings:\n        role: coding\n",
        encoding="utf-8",
    )
    command = ["env", f"HERMES_MANAGED_DIR={managed}", "hermes", "-p", "work", "petasos"]
    migrate = [*command, "config", "migrate", "--write", "--proceed"]
    old = "petasos:\n  enabled: false\n  presidio_entities: [CREDIT_CARD, {}]\n"
    config.write_text(_ON + old.format("UK_NHS"), encoding="utf-8")
    refused = _run(petasos_wheel, root, migrate)
    assert refused.returncode == 2 and "UK_NHS" in refused.stdout, refused.stdout + refused.stderr
    assert _written(config) == _ON + old.format("UK_NHS")

    config.write_text(_ON + old.format("PERSON"), encoding="utf-8")
    stored = _run(petasos_wheel, root, migrate)
    assert stored.returncode == 0, stored.stdout + stored.stderr
    assert 'role stays "coding"' in stored.stdout
    shown = _run(petasos_wheel, root, [*command, "doctor", "--json"])
    detail = json.loads(shown.stdout)["detail"]
    assert detail["role"] == "coding" and detail["petasos_enabled"] is False
    values = {row["path"]: row["value"] for row in detail["resolved"]}
    assert values["scanners.presidio.entities"] == ["CREDIT_CARD", "PERSON"]
