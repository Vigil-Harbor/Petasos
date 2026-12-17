"""An option before a package manager's verb does not hide what the verb does."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.guard.guardrail import recognize

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit


def _hit(tmp_path: Path, command: str) -> GuardrailHit | None:
    return recognize("terminal", {"command": command}, environ={}, cwd=str(tmp_path))


@pytest.mark.parametrize(
    "command",
    [
        "pip -q uninstall petasos",
        "pip -qq -v uninstall -y petasos",
        "pip --disable-pip-version-check uninstall petasos",
        "pip --log out.txt uninstall petasos",
        "pip --log=out.txt uninstall petasos",
        "pip --timeout 5 -q install -U petasos",
        "pip3 -q uninstall petasos",
        "python -m pip -q uninstall petasos",
        "uv -q pip uninstall petasos",
        "uv pip -q uninstall petasos",
        "uv -q pip --color never uninstall petasos",
        "uv --directory /tmp remove petasos",
        "uv --project /tmp -q add petasos",
        "uv tool --quiet uninstall petasos",
        "uv --offline tool -q upgrade petasos",
        "sudo pip -q uninstall petasos",
        "bash -c 'pip -q uninstall petasos'",
    ],
)
def test_a_package_change_is_recognised_behind_options(tmp_path: Path, command: str) -> None:
    hit = _hit(tmp_path, command)

    assert hit is not None
    assert hit.kind == "package"


def test_the_value_of_an_option_may_be_spelled_like_a_verb(tmp_path: Path) -> None:
    assert _hit(tmp_path, "pip --log uninstall uninstall petasos") is not None
    assert _hit(tmp_path, "pip --log list uninstall petasos") is not None
    assert _hit(tmp_path, "uv --directory pip pip uninstall petasos") is not None


@pytest.mark.parametrize(
    "command",
    [
        "pip -q show petasos",
        "pip -q list",
        "pip --log out.txt show petasos",
        "pip -q uninstall requests",
        "pip -q uninstall petasos-2fa",
        "pip --cache-dir petasos uninstall requests",
        "uv -q pip show petasos",
        "uv pip -q tree",
        "uv --project petasos remove requests",
        "uv --directory petasos run pytest",
    ],
)
def test_a_read_or_another_package_behind_options_is_not_a_change(
    tmp_path: Path, command: str
) -> None:
    assert _hit(tmp_path, command) is None
