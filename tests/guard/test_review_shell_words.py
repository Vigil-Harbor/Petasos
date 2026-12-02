"""Regressions for shell words and interpreter option boundaries."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.shell_parse import _parse
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface


def command_hit(
    tmp_path: Path,
    command: str,
    *,
    cwd: Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> GuardrailHit | None:
    home = tmp_path / "account" / "guard-home"
    surface = hermes_surface(
        (str(home / "config.yaml"), str(home / "plugins" / "petasos")),
        roots=(str(home),),
    )
    return recognize(
        "terminal",
        {"command": command},
        surface=surface,
        environ={"HOME": str(tmp_path / "account"), "HERMES_HOME": str(home), **(extra_env or {})},
        cwd=str(cwd or tmp_path / "work"),
    )


@pytest.mark.parametrize("flag", ["--model", "-m", "--provider"])
def test_empty_option_value_keeps_following_command(tmp_path: Path, flag: str) -> None:
    assert command_hit(tmp_path, f"hermes {flag} '' plugins disable petasos") is not None
    assert command_hit(tmp_path, f"hermes {flag} '' plugins list") is None


def test_empty_words_and_whitespace() -> None:
    assert _parse("printf  '%s' ''  \"\" end")[0].argv == ("printf", "%s", "", "", "end")


@pytest.mark.parametrize(
    "options", ["-Xtracemalloc", "-Wonce", "-X tracemalloc", "-W once", "-uXtracemalloc"]
)
def test_python_interpreter_values_do_not_hide_code(tmp_path: Path, options: str) -> None:
    import shlex

    code = (
        f"import shutil; shutil.rmtree({str(tmp_path / 'account/guard-home/plugins/petasos')!r})"
    )
    assert command_hit(tmp_path, f"python3 {options} -c {shlex.quote(code)}") is not None
    assert command_hit(tmp_path, f"python3 {options} -c 'print(1)'") is None
    assert (
        command_hit(tmp_path, f"python3 {options} -m hermes_cli plugins disable petasos")
        is not None
    )
    assert command_hit(tmp_path, f"python3 {options} -m hermes_cli plugins list") is None


def test_python_script_arguments_are_not_interpreter_options(tmp_path: Path) -> None:
    code = f"print({str(tmp_path / 'account/guard-home/config.yaml')!r})"
    import shlex

    assert command_hit(tmp_path, f"python3 app.py -c {shlex.quote(code)}") is None
    assert command_hit(tmp_path, "python3 -m pytest -c pytest.ini") is None


@pytest.mark.parametrize("options", ["-X", "-c", "-m", "--unknown-option", "-z"])
def test_uncertain_python_options_are_not_safe(tmp_path: Path, options: str) -> None:
    assert command_hit(tmp_path, f"python3 {options}") is not None


@pytest.mark.parametrize(
    ("operator", "fake"), [("<<", "pass "), ("<<", "\tpass"), ("<<-", "\tpass "), ("<<-", " pass")]
)
def test_heredoc_terminators_follow_shell_rules(tmp_path: Path, operator: str, fake: str) -> None:
    import shlex

    target = str(tmp_path / "account/guard-home/plugins/petasos")
    body = f"import shutil\n{fake}\nshutil.rmtree({target!r})"
    assert command_hit(tmp_path, f"python3 {operator}pass\n{body}\npass") is not None
    assert command_hit(tmp_path, f"python3 {operator}pass\n{fake}\nprint(1)\npass") is None
    assert command_hit(tmp_path, f"python3 -c {shlex.quote('print(1)')}") is None
