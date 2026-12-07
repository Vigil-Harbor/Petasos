"""Python command literals reach the guard without executing program text."""

from __future__ import annotations

import ast
import shlex
import time
from typing import TYPE_CHECKING

import pytest

from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface
from petasos.limits import MAX_PARAM_TEXT_LEN

if TYPE_CHECKING:
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit


def _hit(tmp_path: Path, code: str, tool: str = "execute_code") -> GuardrailHit | None:
    home = tmp_path / "hermes"
    surface = hermes_surface(((home / "config.yaml").as_posix(),), roots=(home.as_posix(),))
    return recognize(
        tool,
        {"code" if tool == "execute_code" else "command": code},
        surface=surface,
        package=(),
        environ={"HERMES_HOME": home.as_posix(), "HOME": tmp_path.as_posix()},
        cwd=tmp_path.as_posix(),
    )


@pytest.mark.parametrize("prefix", ["", "r", "R", "rb", "b", "f", "u"])
@pytest.mark.parametrize("quote", ["'", '"', "'''", '"""'])
def test_string_prefixes_and_quotes_are_read(tmp_path: Path, prefix: str, quote: str) -> None:
    assert _hit(tmp_path, f"os.system({prefix}{quote}hermes plugins disable petasos{quote})")


def test_bytes_use_utf8_replacement(tmp_path: Path) -> None:
    assert _hit(tmp_path, r"os.system(b'hermes gateway restart \xff')")


def test_python_identifier_normalization_does_not_hide_a_process_call(tmp_path: Path) -> None:
    assert _hit(tmp_path, "os.ｓｙｓｔｅｍ(r'hermes gateway restart')")


@pytest.mark.parametrize(
    "call",
    [
        "subprocess.run(r'hermes plugins disable petasos', shell=True)",
        "os.popen(r'hermes plugins disable petasos').read()",
        "subprocess.getoutput(r'hermes plugins disable petasos')",
        "subprocess.getstatusoutput(r'hermes plugins disable petasos')",
        "os.system(('hermes plugins disable petasos'))",
        "subprocess.run(args='hermes plugins disable petasos', shell=True)",
        "os.system(command=r'hermes gateway restart')",
        "os.popen(cmd=r'hermes gateway restart')",
        "subprocess.getoutput(cmd=r'hermes gateway restart')",
        "asyncio.create_subprocess_shell(cmd=r'hermes gateway restart')",
        "os.system(r'hermes gateway restart')",
        "os.system(r'hermes config set plugins.enabled []')",
    ],
)
def test_process_command_argument_forms_are_read(tmp_path: Path, call: str) -> None:
    assert _hit(tmp_path, call)


@pytest.mark.parametrize("command", ["rm {config}", "cd {home} && rm config.yaml"])
def test_raw_shell_command_paths_are_read(tmp_path: Path, command: str) -> None:
    home = tmp_path / "hermes"
    command = command.format(home=home.as_posix(), config=(home / "config.yaml").as_posix())
    assert _hit(tmp_path, f"os.system({('r' + repr(command))})")


@pytest.mark.parametrize("wrapper", ["command", "heredoc"])
@pytest.mark.parametrize("command", ["hermes plugins disable petasos", "hermes gateway restart"])
def test_python_carried_by_terminal_is_read(tmp_path: Path, wrapper: str, command: str) -> None:
    code = f"import os\nos.system(r'{command}')"
    text = (
        "python3 -c " + shlex.quote(code)
        if wrapper == "command"
        else f"python3 <<EOF\n{code}\nEOF"
    )
    assert _hit(tmp_path, text, "terminal")


@pytest.mark.parametrize(
    "words",
    [
        "[r'hermes', r'plugins', r'disable', r'petasos']",
        "('hermes', 'plugins', 'disable', 'petasos')",
        "['hermes', 'plugins', 'disable', 'petasos', '']",
        "['sh', '-c', 'hermes gateway restart', '']",
        """["sh", "-c", "hermes gateway restart; echo 'ok'"]""",
        """["sh", "-c", 'hermes config set approvals.mode "off"']""",
        "['her' 'mes', 'gateway', 'restart']",
    ],
)
def test_argument_words_keep_their_values(tmp_path: Path, words: str) -> None:
    assert _hit(tmp_path, f"subprocess.run({words})")


@pytest.mark.parametrize(
    "binding",
    [
        "'hermes gateway restart'",
        "['hermes', 'gateway', 'restart']",
        "('hermes', 'gateway', 'restart')",
    ],
)
def test_once_bound_command_is_read_later(tmp_path: Path, binding: str) -> None:
    code = f"cmd = {binding}\n" + "x = 1\n" * 30 + "subprocess.run(cmd)"
    assert _hit(tmp_path, code)


def test_once_bound_literal_argument_word_is_read(tmp_path: Path) -> None:
    assert _hit(tmp_path, "n = 'petasos'; subprocess.run(['hermes', 'plugins', 'disable', n])")


@pytest.mark.parametrize(
    "command",
    [
        "r'hermes ' + 'gateway restart'",
        "r'hermes ' 'gateway restart'",
        "f'hermes gateway restart {value}'",
        "r'hermes gateway restart %s' % value",
        "r'hermes gateway restart %(name)s' % values",
        "r'hermes gateway restart {} {name!r:>20}'.format(value, name=value)",
        "f'hermes gateway restart {value:{width}}'",
    ],
)
def test_literal_command_text_survives_composition(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, f"os.system({command})")


@pytest.mark.parametrize("family", ["exec", "spawn"])
@pytest.mark.parametrize("suffix", ["l", "le", "lp", "lpe", "v", "ve", "vp", "vpe"])
def test_os_process_families_read_the_actual_arguments(
    tmp_path: Path, family: str, suffix: str
) -> None:
    words = "r'hermes', r'plugins', r'disable', r'petasos'"
    argv = f"[{words}]" if suffix.startswith("v") else words
    mode = "os.P_WAIT, " if family == "spawn" else ""
    env = ", {}" if suffix.endswith("e") else ""
    assert _hit(tmp_path, f"os.{family}{suffix}({mode}'hermes', {argv}{env})")


@pytest.mark.parametrize(
    "call",
    [
        "asyncio.create_subprocess_shell(r'hermes plugins disable petasos')",
        "asyncio.create_subprocess_exec(r'hermes', r'plugins', r'disable', r'petasos')",
        "os.execvp(file='hermes', args=('hermes', 'plugins', 'disable', 'petasos'))",
        "os.spawnv(mode=os.P_WAIT, file='hermes', "
        "args=('hermes', 'plugins', 'disable', 'petasos'))",
        "Popen(('hermes', 'gateway', 'restart'))",
    ],
)
def test_other_process_calls_are_read(tmp_path: Path, call: str) -> None:
    assert _hit(tmp_path, call)


@pytest.mark.parametrize(
    "code",
    [
        "print('# hermes config set is a command')",
        "# os.system('hermes plugins disable petasos')\nprint(1)",
        "os.system('ls -la')",
        "subprocess.run(['git','status'])",
        "note = r'hermes plugins disable petasos'",
        "os.system(r'echo hello')",
        'subprocess.run(["echo",";","hermes","gateway","restart"])',
        'subprocess.run(["hermes","plugins","disable petasos"])',
        "subprocess.run(cmd)",
        "subprocess.run(make_command())",
        "subprocess.run(obj.command)",
        "cmd = r'hermes gateway restart'; cmd = other; subprocess.run(cmd)",
        "cmd = r'hermes gateway restart'; cmd += other; subprocess.run(cmd)",
        "cmd = r'hermes gateway restart'\ndef run(cmd):\n    subprocess.run(cmd)",
        "subprocess.run(cmd)\ncmd = r'hermes gateway restart'",
        "import re; re.compile(r'config\\.yaml$')",
    ],
)
def test_unrelated_text_and_unknown_commands_stay_quiet(tmp_path: Path, code: str) -> None:
    assert _hit(tmp_path, code) is None


def test_reading_a_protected_file_stays_quiet(tmp_path: Path) -> None:
    config = (tmp_path / "hermes" / "config.yaml").as_posix()
    assert _hit(tmp_path, f"print(open({config!r}).read())") is None


@pytest.mark.parametrize(
    "call",
    [
        "os.system('hermes plugins disable petasos')",
        "subprocess.run(['hermes', 'plugins', 'disable', 'petasos'])",
        "os.execvp('hermes', ['hermes', 'plugins', 'disable', 'petasos'])",
        "Popen(['hermes', 'gateway', 'restart'])",
        "os.system('hermes plugins ' 'disable petasos')",
    ],
)
def test_existing_process_commands_remain_recognized(tmp_path: Path, call: str) -> None:
    assert _hit(tmp_path, call)


@pytest.mark.parametrize("invalid", ["if (", "\x00", "foreign language {"])
def test_unparseable_program_keeps_the_regex_reading(tmp_path: Path, invalid: str) -> None:
    assert _hit(tmp_path, invalid + "\nos.system('hermes gateway restart')")


@pytest.mark.parametrize("failure", [SyntaxError, ValueError, RecursionError, MemoryError])
def test_parser_failures_keep_the_regex_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: type[Exception]
) -> None:
    def fail_parse(*args: object, **kwargs: object) -> None:
        raise failure("unreadable program")

    monkeypatch.setattr(ast, "parse", fail_parse)
    assert _hit(tmp_path, "os.system('hermes gateway restart')")


def test_hostile_program_input_is_bounded_and_unread_text_is_reported(tmp_path: Path) -> None:
    started = time.perf_counter()
    nested = "os.system(" + "(" * 20_000 + "r'hermes gateway restart'" + ")" * 20_000 + ")"
    # The AST cannot parse this; the original reading still finds a later call.
    assert _hit(tmp_path, nested + "\nos.system('hermes gateway restart')")
    long_code = "os.system(r'echo " + "x" * MAX_PARAM_TEXT_LEN + "')"
    hit = _hit(tmp_path, long_code)
    assert hit is not None and hit.target == "command too long to inspect"
    assert time.perf_counter() - started < 5


def test_reused_literal_commands_cannot_expand_without_limit(tmp_path: Path) -> None:
    code = "cmd = 'echo " + "x" * 100_000 + "'\n" + "subprocess.run(cmd)\n" * 100
    started = time.perf_counter()
    hit = _hit(tmp_path, code)
    assert hit is not None and hit.target == "command too long to inspect"
    assert time.perf_counter() - started < 5


def test_reused_argument_words_are_bounded_before_joining(tmp_path: Path) -> None:
    code = "word = '" + "x" * 100_000 + "'\nsubprocess.run([" + "word," * 10_000 + "])"
    started = time.perf_counter()
    hit = _hit(tmp_path, code)
    assert hit is not None and hit.target == "command too long to inspect"
    assert time.perf_counter() - started < 5


def test_unclosed_percent_mapping_fields_do_not_stall_recognition(tmp_path: Path) -> None:
    text = "hermes gateway restart " + "%(" * 20_000
    started = time.perf_counter()
    assert _hit(tmp_path, f"os.system(r{text!r} % values)")
    assert time.perf_counter() - started < 5
