"""A word loosens a match only when the program certainly receives it."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface


def _hit(tmp_path: Path, command: str | list[str]) -> GuardrailHit | None:
    home = tmp_path / "hermes"
    config = str(home / "config.yaml")
    return recognize(
        "terminal",
        {"command": command},
        protected=(config,),
        surface=hermes_surface((config,), roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(tmp_path / "work"),
    )


@pytest.mark.parametrize(
    "command",
    [
        "hermes update -- --check",
        "python -m hermes_cli.main update -- --plan",
        r"find . -maxdepth 0 -exec hermes update \; -name --check",
        "find . -exec hermes update {} + -name --check",
        r"tmux new-session hermes update \; display --check",
        "hermes update ${X# --check }",
        "hermes update -y${X# --check }",
        "hermes update --yes${X# --check }",
        "hermes update -y",
        "hermes update -f",
        "hermes update $X --check",
        "hermes update --branch ${X# --check }",
        "hermes update --branch $(printf x) --check",
        "hermes update --branch -- --check",
        "hermes update -y -- --check",
        "hermes update -y # --check",
        r"find . -maxdepth 0 -exec hermes update -y \; -name --check",
        "powershell -c 'Start-Process hermes update -V --check'",
        "powershell -c 'Start-Process hermes update -y -RedirectStandardOutput --check'",
        "powershell -c 'Start-Process hermes update -RedirectStandardOutput --check'",
        "powershell -c 'start hermes -ArgumentList update -RedirectStandardError --check'",
        ["hermes", "update", "#", "--check"],
        ["hermes", "update", "--", "--check"],
    ],
)
def test_a_read_only_flag_hermes_may_not_receive_does_not_clear_an_update(
    tmp_path: Path, command: str | list[str]
) -> None:
    hit = _hit(tmp_path, command)
    assert hit is not None and hit.target == "hermes update"


@pytest.mark.parametrize(
    "command",
    [
        r"find . -maxdepth 0 -exec hermes update \; -name -h",
        r"find . -maxdepth 0 -exec hermes gateway restart \; -name -h",
        "find . -exec hermes gateway restart {} + -name --help",
        "hermes gateway restart ${X# -h }",
        "powershell -c 'Start-Process hermes gateway restart -RedirectStandardOutput -h'",
        "hermes -p -h gateway restart",
        r"find . -exec petasos config set a b \; -name -h",
        r"find . -exec hermes --safe-mode chat \; -name -h",
        r"find . -exec env HERMES_HOME=/tmp/x hermes chat \; -name -h",
    ],
)
def test_a_help_flag_hermes_may_not_receive_does_not_clear_a_change(
    tmp_path: Path, command: str
) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        r"find . -maxdepth 0 -exec hermes plugins update \; -name notes",
        "hermes plugins update ${X# notes }",
        "hermes plugins update $NAME",
        "hermes plugins update -y",
        "hermes plugins update -y petasos",
        "hermes plugins update -y # notes",
        "hermes plugins update -- notes",
        r"tmux new-session hermes plugins \; display list",
    ],
)
def test_a_target_hermes_may_not_receive_does_not_clear_an_update_of_everything(
    tmp_path: Path, command: str
) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "hermes update --check",
        "hermes update --yes --check",
        "hermes update -y --check",
        "hermes update --check -y",
        'branch=main; hermes update --branch "$branch" --check',
        "hermes update --branch=${branch} --check",
        "hermes update -f --plan",
        "hermes plugins update -f notes",
        "hermes plugins update -y -f notes",
        "timeout 60 hermes update -y --plan",
        "hermes plugins update -y notes",
        "hermes plugins update -y owner/notes@main",
        "hermes update --check --branch main",
        "hermes update --branch main --check",
        "hermes update --branch=main --plan",
        "hermes update --check 2>&1 | tail -5",
        "hermes update --check && echo current",
        "timeout 60 hermes update --list-venv-holders",
        "python -m hermes_cli.main update --install-id",
        "pwsh -c 'hermes update --check'",
        ["hermes", "update", "--check"],
        "hermes update --help",
        "hermes gateway restart --help",
        "hermes gateway start -h",
        "hermes --safe-mode --help",
        "hermes plugins install owner/petasos --help",
        "petasos config set --help",
        "hermes plugins list",
        "hermes plugins update notes",
        "hermes plugins update owner/notes@main",
    ],
)
def test_the_ordinary_read_only_forms_do_not_ask(tmp_path: Path, command: str | list[str]) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "command",
    [
        r"find . -exec hermes update \;",
        r"find . -execdir hermes gateway restart \;",
        r"find . -name python -ok hermes gateway restart \;",
        r"find . -exec ls {} \; -exec hermes update \;",
        r"find . -exec grep -q hermes {} \; -exec hermes update \;",
        r"find . -exec find . -exec hermes update \; \;",
        r"find . -exec env hermes update \;",
        r"find . -exec xargs hermes update \;",
        r"find . -exec git -C x hermes update \;",
        "find . -exec sh -c 'hermes gateway restart' {} +",
        r"timeout 5 find . -exec env HERMES_HOME=/tmp/x hermes chat \;",
    ],
)
def test_a_command_find_starts_is_judged(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "find . -name hermes",
        r"find . -name '*.py' -exec grep -l hermes {} \;",
        r"find . -type f -exec wc -l {} +",
        "find petasos -type f -name '*.py' -exec grep -l -e hermes -e update {} +",
        r"find . -execdir grep -e hermes -e gateway -e restart {} \;",
        r"find . -ok env grep -e hermes -e update {} \;",
        r"find . -exec echo hermes update {} \;",
        r"find . -type d -name .git -execdir git grep -l -e hermes -e update \;",
        r"find . -exec git -C {} grep -e hermes -e plugins -e update \;",
        r"find . -exec sh -c 'echo hermes update' \;",
        r"find . -maxdepth 0 -exec hermes update --check \;",
        r"find . -maxdepth 0 -exec hermes plugins list \;",
        r"find build -name '*.pyc' -exec rm {} \;",
    ],
)
def test_ordinary_find_commands_do_not_ask(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "git grep -l -e hermes -e update",
        "git -C repo grep -n -e hermes -e plugins -e update -- src",
        "ag -e hermes -e update",
        "find . -type f -print0 | xargs -0 grep -l -e hermes -e update",
        "ls | xargs -n 1 grep -e hermes -e gateway -e restart",
    ],
)
def test_search_patterns_are_not_a_command(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "git grep --open-files-in-pager hermes update",
        "ag --pager hermes update",
        "xargs -0 hermes update",
        "xargs -n 1 env hermes update",
        "echo env | xargs -I grep grep hermes update",
        "echo env | xargs --replace=grep grep hermes update",
        "git hermes update",
    ],
)
def test_a_search_that_may_start_a_command_is_judged(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is not None
