"""Python command literals reach the guard without executing program text."""

from __future__ import annotations

import ast
import shlex
import time
from typing import TYPE_CHECKING

import pytest

from petasos.guard import bounds
from petasos.guard.guardrail import recognize
from petasos.guard.process_calls import _ast_commands, _import_names
from petasos.guard.program import _embedded, _strip_python_comments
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
    command = command.format(
        home=shlex.quote(home.as_posix()), config=shlex.quote((home / "config.yaml").as_posix())
    )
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
    hit = _hit(tmp_path, "os.system('hermes gateway restart')")
    assert hit is not None and hit.target != "command too long to inspect"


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


def test_percent_fields_without_a_conversion_do_not_stall_recognition(tmp_path: Path) -> None:
    text = "hermes gateway restart %" + "0" * 30_000
    started = time.perf_counter()
    assert _hit(tmp_path, f"os.system({text!r} % ())")
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize(
    "call",
    ["os.system(t.format(''))", "os.system(p % w)", "os.system(''.join(w))"],
)
def test_text_bound_once_and_read_by_many_calls_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: str
) -> None:
    # Time enough for the work to end by its own budget.
    monkeypatch.setattr(bounds, "_MOST_SECONDS", 30.0)

    def cost(length: int) -> float:
        # Every call reads the whole template or sequence and emits nothing.
        code = (
            "t = '" + "{0}" * length + "'\n"
            "p = '" + "%s" * length + "'\n"
            "w = (" + "''," * length + ")\n" + (call + "\n") * 10_000
        )
        started = time.process_time()
        hit = _hit(tmp_path, code)
        assert hit is not None and hit.target == "command too long to inspect"
        return time.process_time() - started

    # A hundred times the text for each call to read. A machine that is busy slows both.
    assert cost(10_000) < 4 * max(cost(100), 0.1)


def test_a_small_template_given_empty_values_is_still_read(tmp_path: Path) -> None:
    code = "t = 'hermes gateway {0}restart'\n" + "os.system(t.format(''))\n" * 50
    hit = _hit(tmp_path, code)
    assert hit is not None and hit.target != "command too long to inspect"


def test_a_field_that_is_not_an_index_keeps_the_commands_read_before_it(tmp_path: Path) -> None:
    # A superscript two is a digit and not a number Python can convert.
    code = (
        "os.system('hermes ' + 'gateway restart')\n"
        "os.system('{\u00b2}'.format(**{'\u00b2': 'echo'}))"
    )
    hit = _hit(tmp_path, code)
    assert hit is not None and hit.target != "command too long to inspect"


def test_an_unread_python_reading_is_kept_to_python_text(tmp_path: Path) -> None:
    word = "x" * 400_000
    code = f"a = '{word}'\nexecv(a, [a, a, a])"
    hit = _hit(tmp_path, code)
    assert hit is not None and hit.target == "command too long to inspect"
    # Node receives the same text as its own program, which names no protected path.
    assert _hit(tmp_path, "node -e " + shlex.quote(code), tool="terminal") is None


@pytest.mark.parametrize(
    "code",
    [
        "def f():\n    import os as m\n    m.system(C)\ndef g():\n    import math as m\n",
        "def g():\n    import math as m\ndef f():\n    import os as m\n    m.system(C)\n",
        "def f():\n    from os import system as go\n    go(C)\n"
        "def g():\n    from shutil import which as go\n",
        "import math as os\ndef f():\n    import os\n    os.system(C)\n",
    ],
)
def test_a_name_imported_twice_keeps_the_process_call_it_may_stand_for(
    tmp_path: Path, code: str
) -> None:
    assert _hit(tmp_path, code.replace("(C)", "('hermes ' + 'gateway restart')"))


def test_every_process_call_a_name_may_stand_for_is_read(tmp_path: Path) -> None:
    # As ``os.system`` the call runs ``hermes``; as ``os.execlp`` it runs the
    # whole command. Each reading is judged.
    code = (
        "from os import system as go\n"
        "from os import execlp as go\n"
        "go('hermes', 'hermes', 'gateway', 'restart')\n"
    )
    assert _hit(tmp_path, code)


def test_an_import_that_is_not_followed_is_recorded_without_its_name() -> None:
    # Each call through the name would otherwise copy the whole imported name.
    long = "package." + "x" * 100_000
    names = _import_names(ast.parse(f"import {long} as m\nfrom {long} import run\nimport os"))
    assert names["os"] == ("os",)
    assert all(len(target) < 40 for targets in names.values() for target in targets)


@pytest.mark.parametrize(
    "call",
    [
        "import importlib as loader\nloader.import_module('os').system(C)",
        "from importlib import import_module as load\nload('os').system(C)",
    ],
)
def test_an_importer_is_followed_through_the_name_it_was_imported_under(
    tmp_path: Path, call: str
) -> None:
    assert _hit(tmp_path, call.replace("(C)", "('hermes ' + 'gateway restart')"))


def test_the_program_keyword_of_an_asynchronous_exec_is_read() -> None:
    assert _ast_commands("asyncio.create_subprocess_exec(program='tool')") == (["tool"], False)
    assert _ast_commands("asyncio.create_subprocess_exec()") == ([], False)


def test_two_calls_with_the_same_text_are_each_judged_once() -> None:
    twice = "os.system('echo ready')\nos.system(r'echo ready')"
    assert _embedded(twice)[0].count("echo ready") == 2
    assert _embedded("os.system('echo ready')")[0].count("echo ready") == 1


_DISABLE = "hermes plugins disable petasos"


@pytest.mark.parametrize(
    "code",
    [
        f"import subprocess as sp\nsp.run(r'{_DISABLE}', shell=True)",
        f"import os as o\no.system(r'{_DISABLE}')",
        f"from os import system\nsystem(r'{_DISABLE}')",
        f"from os import system as s\ns(r'{_DISABLE}')",
        f"from subprocess import run\nrun(r'{_DISABLE}', shell=True)",
        "from subprocess import call as go\ngo([r'hermes', 'plugins', 'disable', 'petasos'])",
        f"from os import *\nsystem(r'{_DISABLE}')",
        f"__import__('os').system(r'{_DISABLE}')",
        f"import importlib\nimportlib.import_module('subprocess').run(r'{_DISABLE}', shell=True)",
        f"from importlib import import_module\nimport_module('os').popen(r'{_DISABLE}')",
    ],
)
def test_a_call_is_read_through_the_name_it_was_imported_under(tmp_path: Path, code: str) -> None:
    assert _hit(tmp_path, code)


@pytest.mark.parametrize(
    "command",
    [
        "' '.join([r'hermes', 'plugins', 'disable', 'petasos'])",
        "' '.join(words)",
        "r'hermes plugins disable %s' % 'petasos'",
        "r'hermes %s disable %s' % ('plugins', 'petasos')",
        "r'hermes plugins disable %(name)s' % {'name': 'petasos'}",
        "r'hermes plugins disable {}'.format('petasos')",
        "r'hermes {1} disable {0}'.format('petasos', 'plugins')",
        "r'hermes plugins disable {name}'.format(name='petasos')",
        "r'hermes plugins{} disable {}'.format('', name)",
        "f'hermes plugins disable {name}'",
        "f'hermes {verb} {name}'",
    ],
)
def test_literal_values_placed_in_a_command_are_read(tmp_path: Path, command: str) -> None:
    words = "words = ('hermes', 'plugins', 'disable', 'petasos')"
    setup = f"name = 'petasos'\nverb = 'plugins disable'\n{words}"
    assert _hit(tmp_path, f"import os\n{setup}\nos.system({command})")


@pytest.mark.parametrize(
    "call",
    [
        "os.execv('/usr/local/bin/hermes', ['x', 'plugins', 'disable', 'petasos'])",
        "os.execvp('hermes', ('python', 'plugins', 'disable', 'petasos'))",
        "os.execl('/usr/local/bin/hermes', 'x', 'plugins', 'disable', 'petasos')",
        "os.spawnl(os.P_WAIT, '/usr/local/bin/hermes', 'x', 'plugins', 'disable', 'petasos')",
        "os.spawnvp(os.P_WAIT, 'hermes', ['x', 'plugins', 'disable', 'petasos'])",
    ],
)
def test_the_program_run_is_the_path_not_the_name_it_is_given(tmp_path: Path, call: str) -> None:
    assert _hit(tmp_path, f"import os\n{call}")


@pytest.mark.parametrize("prefix", ["r", "b", "rb", "f"])
def test_a_prefixed_string_is_read_in_text_python_cannot_parse(
    tmp_path: Path, prefix: str
) -> None:
    assert _hit(tmp_path, f"import os\nos.system({prefix}'{_DISABLE}')\nthis is not python (")


@pytest.mark.parametrize(
    "code",
    [
        "import subprocess as sp\nsp.run(['git', 'status'])",
        "from os import system\nsystem('ls -la')",
        "from shutil import which as system\nsystem('hermes')",
        f"import json as subprocess\nsubprocess.run(r'{_DISABLE}')",
        "print(' '.join([r'hermes', 'plugins', 'disable', 'petasos']))",
        "text = r'hermes plugins disable %s' % 'petasos'",
        "import os\nos.system('echo %s' % 'petasos')",
        "import os\nos.system('hermes plugins disable %s' % name)",
        "import os\nos.system(f'hermes plugins list {name}')",
        "import os\nos.execl('/bin/echo', 'hermes', 'plugins', 'disable', 'petasos')",
        f'def f():\n    """Never run os.system(r\'{_DISABLE}\')."""\n    return 1',
    ],
)
def test_ordinary_programs_using_the_same_forms_stay_quiet(tmp_path: Path, code: str) -> None:
    assert _hit(tmp_path, code) is None


@pytest.mark.parametrize(
    "command",
    [
        "'" + "{0}" * 20 + "'.format(big)",
        "'" + "%s" * 20 + "' % (" + "big, " * 20 + ")",
        "f'" + "{big}" * 20 + "'",
        "''.join([" + "big, " * 20 + "])",
    ],
)
def test_repeated_inserted_values_cannot_expand_without_limit(
    tmp_path: Path, command: str
) -> None:
    code = "import os\nbig = 'echo " + "x" * 100_000 + "'\nos.system(" + command + ")"
    hit = _hit(tmp_path, code)
    assert hit is not None and hit.target == "command too long to inspect"


@pytest.mark.parametrize(
    "code",
    [
        # The first triple quote is escaped, so the hash is inside the string.
        'from os import system as s\ns("""echo \'\\"""#\'; hermes plugins disable petasos""")\n',
        'import os\nos.system(r"""echo \'\\"""#\'; hermes gateway restart""")\n',
    ],
)
def test_an_escaped_triple_quote_does_not_end_the_string(tmp_path: Path, code: str) -> None:
    compile(code, "<test>", "exec")
    assert _hit(tmp_path, code)
    # Without the code after it, the quoted hash names nothing.
    assert _hit(tmp_path, code.split(";")[0] + '""")\n') is None


def test_the_comment_stripper_keeps_an_escaped_triple_quote_in_the_string() -> None:
    code = 'x = """a\\""" # b"""  # gone\ny = 1'
    assert _strip_python_comments(code) == 'x = """a\\""" # b"""  \ny = 1'
