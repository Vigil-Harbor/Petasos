"""A Python program's file calls are judged as the commands they stand for."""

from __future__ import annotations

import shlex
import sys
import time
from typing import TYPE_CHECKING

import pytest

from petasos.guard import file_calls, shell
from petasos.guard.file_calls import _file_script
from petasos.guard.guardrail import recognize
from petasos.guard.process_calls import _CommandLiterals
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from petasos.guard.surface import GuardrailHit

_IMPORTS = "import glob, os, shutil, subprocess\nfrom pathlib import Path\n"


@pytest.fixture
def judge(tmp_path: Path) -> Callable[[str, str], GuardrailHit | None]:
    """Recognise ``code``, where ``@`` is the folder that holds the Hermes home ``apps/hermes``."""
    home = tmp_path / "apps" / "hermes"
    (home / "plugins" / "petasos").mkdir(parents=True)
    (home / "config.yaml").write_text("")
    (tmp_path / "work" / "notes").mkdir(parents=True)
    protected = (str(home / "config.yaml"), str(home / "plugins" / "petasos"))

    def run(code: str, tool: str = "execute_code") -> GuardrailHit | None:
        text = code.replace("@", tmp_path.as_posix())
        if tool == "shell":
            tool, command = "terminal", text
        else:
            text = _IMPORTS + text
            command = f"python3 -c {shlex.quote(text)}"
        return recognize(
            tool,
            {"code": text} if tool != "terminal" else {"command": command},
            protected=protected,
            surface=hermes_surface(protected, roots=(str(home),)),
            package=(),
            environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
            cwd=str(tmp_path / "work"),
        )

    return run


@pytest.mark.parametrize("tool", ["execute_code", "terminal"])
@pytest.mark.parametrize(
    "code",
    [
        # A folder above the protected one is moved, removed or locked.
        "shutil.move('@/apps', 'x')",
        "os.rename('@/apps', 'x')",
        "os.rename(src='@/apps', dst='x')",
        "os.rename('@/apps', target())",
        "shutil.rmtree('@/apps')",
        "shutil.rmtree(Path.home())",
        "Path('@/apps').rename('x')",
        "os.chmod('@/apps', 0)",
        # However its path is built.
        "p = Path('@') / 'apps'\nshutil.rmtree(p)",
        "shutil.rmtree(os.path.join('@', 'apps'))",
        "shutil.rmtree(Path.home() / 'apps')",
        "shutil.rmtree(os.path.expanduser('~/apps'))",
        "shutil.rmtree(Path(os.environ['HERMES_HOME']).parent)",
        "shutil.rmtree('../apps')",
        "for p in Path('@').iterdir():\n    shutil.move(p, 'x')",
        "for p in glob.glob('@/*'):\n    shutil.move(p, 'x')",
        "for n in os.listdir('@'):\n    shutil.move(os.path.join('@', n), 'x')",
        "[shutil.rmtree(p) for p in sorted(Path('@').glob('a*'))]",
        "for p in Path('@/apps/hermes').iterdir():\n    os.path.isfile(p) and os.remove(p)",
        "for p in glob.glob('@/apps/hermes/*.yaml'):\n    open(p, 'w').write('x')",
        # One name in several loops means what the loop around it goes through.
        "for p in Path('a').iterdir():\n    print(p)\n"
        "for p in Path('@/apps/hermes').iterdir():\n    os.remove(p)",
        "for p in Path('@/apps/hermes').iterdir():\n"
        "    print([p for p in Path('a').iterdir()])\n    os.remove(p)",
        "subprocess.run(['rm', '-rf', os.path.join('@', 'apps')])",
        "subprocess.run(['mv', str(Path('@') / 'apps'), target()], check=True)",
        # A path that cannot be read where it is used, and that the program builds elsewhere.
        "def f(p):\n    shutil.rmtree(p)\nf('@/apps')",
        "def f(p):\n    shutil.rmtree(f'{p}/hermes')\nf(Path.home() / 'apps')",
        "def f(p):\n    os.system(f'rm -rf {p}')\nf('@/apps')",
        "def f(p):\n    subprocess.run(['cp', 'x', p])\n"
        "f(Path.home() / 'apps/hermes/config.yaml')",
        "def save(p):\n    open(p, 'w').write('x')\nsave(Path.home() / 'apps/hermes/config.yaml')",
        "p = 'notes'\np = '@/apps'\nshutil.rmtree(p)",
        "p = Path.home()\np = p / 'apps'\nshutil.rmtree(p)",
        "p = Path.home()\np /= 'apps'\nshutil.rmtree(p)",
        "a, b = '@/apps', 'x'\nshutil.move(a, b)",
        "for d in ['a', '@/apps']:\n    shutil.rmtree(d)",
        "for a, _, b in os.walk('@/apps'):\n    [os.remove(os.path.join(a, n)) for n in b]",
        "if (p := Path.home() / 'apps').exists():\n    shutil.rmtree(p)",
        "class C:\n    d = Path.home() / 'apps'\nshutil.rmtree(C.d)",
        "shutil.rmtree({'a': '@/apps'}['a'])",
        "shutil.rmtree(Path.home() / name)",
        "def link(a, b):\n    os.symlink(a, b)\nlink('@/apps/hermes', 'v')\n"
        "open('v/config.yaml', 'w')",
        "f = shutil.rmtree\nf('@/apps')",
        "list(map(shutil.rmtree, ['@/apps']))",
        "getattr(shutil, 'rmtree')('@/apps')",
        "getattr(shutil, 'rm' + 'tree')('@/apps')",
        # A template is filled with what it is given, and never with a word of the guard's own.
        "home = os.environ['HOME']\nshutil.rmtree(f'{home}/apps')",
        "shutil.rmtree('%s/apps' % os.environ['HOME'])",
        "shutil.rmtree('{}/apps'.format(Path.home()))",
        "shutil.rmtree('/'.join([os.environ['HOME'], 'apps']))",
        # In many pieces, or beneath many wrappers.
        "shutil.rmtree(" + " + ".join(repr(c) for c in "~/apps" + "/." * 60) + ")",
        "shutil.rmtree(" + "Path(" * 40 + "Path.home() / 'apps'" + ")" * 40 + ")",
        "shutil.rmtree(" + "Path(" * 90 + "'~/ap' + 'ps'" + ")" * 90 + ")",
        # However the call is named.
        "import shutil as s\ns.move('@/apps', 'x')",
        "from shutil import move as m\nm('@/apps', 'x')",
        "from shutil import *\nrmtree('@/apps')",
        "__import__('shutil').rmtree('@/apps')",
        # A link the program makes, and a folder it enters.
        "os.symlink('@/apps/hermes', 'v')\nopen('v/config.yaml', 'w').write('x')",
        "os.symlink('@/apps/hermes', 'v')\nPath('v/config.yaml').write_text('x')",
        "Path('v').symlink_to('@/apps/hermes')\nPath('v/config.yaml').unlink()",
        "os.symlink('@/apps/hermes', 'v')\nsubprocess.run('echo x > v/config.yaml', shell=True)",
        "os.symlink('@/apps/hermes', 'v')\nsubprocess.run(['cp', 'e', 'v/config.yaml'])",
        "os.symlink('@/apps/hermes/plugins', 'v')\nopen('v/petasos/x.py', 'a')",
        "def w():\n    open('v/config.yaml', 'w')\nos.symlink('@/apps/hermes', 'v')\nw()",
        "os.chdir('@')\nshutil.rmtree('apps')",
        "os.chdir('@/apps/hermes/plugins')\nshutil.rmtree('petasos')",
    ],
)
def test_a_change_made_by_file_calls_is_a_change(
    judge: Callable[..., GuardrailHit | None], code: str, tool: str
) -> None:
    assert judge(code, tool) is not None


@pytest.mark.parametrize("tool", ["execute_code", "terminal"])
@pytest.mark.parametrize(
    "code",
    [
        "shutil.move('notes', 'archive')",
        "shutil.rmtree('build')",
        "shutil.rmtree(tmp)",
        "subprocess.run(['rm', '-rf', os.path.join('@', 'work', 'build')])",
        "subprocess.run(['ls', os.path.join('@', 'apps')])",
        "subprocess.run([tool(), '@/apps'])",
        "for p in Path('@/apps/hermes').iterdir():\n    print(p.read_text())",
        "os.replace('notes.tmp', 'notes')",
        "for p in Path('.').glob('*.pyc'):\n    p.unlink()",
        "for p in Path('@/apps/hermes').iterdir():\n    print(p)\n"
        "for p in Path('a').iterdir():\n    os.remove(p)",
        "shutil.copytree('@/apps', 'backup')",
        # A path that cannot be read, where the program changes nothing it names.
        "shutil.rmtree(sys.argv[1])",
        "for a, _, b in os.walk('.'):\n    [os.remove(os.path.join(a, n)) for n in b]",
        "home = Path.home()\nout = home / 'report'\n"
        "def clean(p):\n    shutil.rmtree(p)\nclean(out)",
        "home = Path.home()\ndef save(p):\n    open(p, 'w')\nsave(home / 'report.txt')",
        "print('@/apps')\nshutil.rmtree(tmp)",
        "p = Path.home() / 'apps/hermes/notes.txt'\nprint(p.read_text())\nshutil.rmtree(tmp)",
        "os.remove(Path.home() / '.cache' / name)",
        "os.rename(name + '.tmp', name)",
        "os.symlink('@/apps/hermes', 'v')\nprint(open('v/config.yaml').read())",
        "os.symlink('notes', 'v')\nopen('v/x', 'w')",
        "os.chdir('@/apps/hermes')\nprint(open('notes.txt').read())",
        "print(os.listdir('@/apps'))\nshutil.rmtree('build')",
        "for p in Path('@/apps').iterdir():\n    print(p)\nshutil.rmtree('build')",
        "print('a'.replace('a', '@/apps'))",
        "frame.rename(columns={'@/apps': 'b'})",
        "open('log', 'a').write('moved @/apps')\nos.rename('a', 'b')",
        "os.rename('a', 'b'",
        # The beginning comes from outside the program.
        "shutil.rmtree(f'{sys.argv[1]}/apps')",
        "shutil.rmtree('%s/apps' % sys.argv[1])",
        "shutil.rmtree('value/apps')\nshutil.rmtree(sys.argv[1] + '/apps')",
        "text = ''\n" + "text = text + 'more words'\n" * 90 + "os.remove(tmp)",
        "for p in p.iterdir():\n    p.unlink()",
    ],
)
def test_ordinary_file_calls_stay_quiet(
    judge: Callable[..., GuardrailHit | None], code: str, tool: str
) -> None:
    assert judge(code, tool) is None


@pytest.mark.parametrize(
    ("call", "twin"),
    [
        ("shutil.rmtree(#)", "rm -rf #"),
        ("shutil.rmtree(#, ignore_errors=True)", "rm -rf #"),
        ("shutil.move(#, 'x')", "mv # x"),
        ("shutil.move('a', #)", "mv a #"),
        ("os.rename(#, 'x')", "mv -T # x"),
        ("os.rename('a', #)", "mv -T a #"),
        ("os.renames(#, 'x')", "mv -T # x"),
        ("os.replace(#, 'x')", "mv -T # x"),
        ("Path(#).rename('x')", "mv -T # x"),
        ("Path(#).replace('x')", "mv -T # x"),
        ("os.chmod(#, 0)", "chmod 0 #"),
        ("Path(#).chmod(0)", "chmod 0 #"),
        ("os.rmdir(#)", "rmdir #"),
        ("Path(#).rmdir()", "rmdir #"),
        ("os.removedirs(#)", "rmdir -p #"),
        ("os.remove(#)", "rm #"),
        ("os.unlink(#)", "rm #"),
        ("Path(#).unlink()", "rm #"),
        ("open(#, 'w')", "tee #"),
        ("Path(#).write_text('x')", "tee #"),
        ("Path(#).touch()", "touch #"),
        ("os.truncate(#, 0)", "truncate -s 0 #"),
        ("shutil.copy('a', #)", "cp a #"),
        ("shutil.copytree('a', #)", "cp -rT a #"),
        ("os.symlink('a', #)", "ln -sT a #"),
    ],
)
def test_a_call_answers_as_its_shell_twin(
    judge: Callable[..., GuardrailHit | None], call: str, twin: str
) -> None:
    """On the Hermes home, the folder above the plugin, the plugin and files in them."""
    plugin = "/plugins/petasos"
    names = ("", "/plugins", plugin, plugin + "/x.py", "/config.yaml", "/notes.txt")
    for name in names:
        expected = judge(twin.replace("#", f"@/apps/hermes{name}"), "shell") is not None
        for path in (
            f"'@/apps/hermes{name}'",
            f"'~/apps/hermes{name}'",
            f"os.path.expanduser('~/apps/hermes{name}')",
            f"Path.home() / 'apps/hermes{name}'",
            f"'../apps/hermes{name}'",
        ):
            assert (judge(call.replace("#", path)) is not None) == expected, (name, path)


def _calls_by_table() -> list[str]:
    path = "os.path.expanduser('~/apps/' + 'x')"
    found = [f"{name}({path}, {path})" for name in file_calls._CALLS if name != "open"]
    for name, (_command, count) in file_calls._METHODS.items():
        found.append(f"Path({path}).{name}({path if count else ''})")
    return [*found, f"open({path}, 'w')"]


@pytest.mark.parametrize("call", [call for call in _calls_by_table() if ".open(" not in call])
def test_each_call_that_is_read_is_enough_to_read_the_program(call: str) -> None:
    # The program names nothing else that would have it read.
    assert _file_script(call, {}), call


def test_a_long_ordinary_program_stays_quiet(judge: Callable[..., GuardrailHit | None]) -> None:
    lines = [f"os.rename('part{n}.tmp', 'part{n}.txt')" for n in range(300)]
    lines += [f"open('part{n}.txt', 'a').write('done')" for n in range(1500)]
    assert judge("\n".join(lines)) is None


@pytest.mark.parametrize(
    "make",
    [
        lambda count: "p = '" + "a" * 50 * count + "'\nos.rename(p, 'x')",
        lambda count: "p = 'a'\n" + "os.rename(p, 'x')\n" * count,
        lambda count: ("os.rename(" + "Path(" * 20 + "'a'" + ")" * 20 + ", 'x')\n") * count,
        lambda count: (
            "a0 = 'a'\n"
            + "".join(f"a{n + 1} = Path(a{n}) / 'b'\n" for n in range(count))
            + f"os.rename(a{count}, 'x')"
        ),
        lambda count: "for p in Path('a').iterdir():\n" + "    os.rename(p, 'x')\n" * count,
        lambda count: "for p in Path('a').iterdir():\n    os.rename(p, 'x')\n" * count,
        lambda count: "[p for p in Path('a').iterdir()]\n" * count + "os.rename(p, 'x')\n" * count,
        lambda count: "os.remove(p)\n" * count + "q('a/b')\n" * count,
        lambda count: "p = 'a'\n" + "p = p + 'b'\n" * count + "os.remove(p)\n",
        lambda count: "os.remove(p)\n" + "q('a' + q('b' + r))\n" * count,
        lambda count: "os.symlink('a', 'b')\n" + "os.system('ls')\n" * count,
    ],
    ids=[
        "long-literal",
        "many-uses",
        "nested",
        "chain",
        "loop",
        "loops",
        "past-loops",
        "unread",
        "given",
        "parts",
        "commands",
    ],
)
def test_the_work_grows_with_the_text(
    judge: Callable[..., GuardrailHit | None],
    monkeypatch: pytest.MonkeyPatch,
    make: Callable[[int], str],
) -> None:
    """Counted, not timed: the calls this reading adds to those made without it."""

    def calls(code: str) -> int:
        made = 0

        def count(_frame: object, event: str, _arg: object) -> None:
            nonlocal made
            made += event in {"call", "c_call"}

        before = sys.getprofile()
        sys.setprofile(count)
        try:
            judge(code)
        finally:
            sys.setprofile(before)
        return made

    codes = make(25), make(100)
    judge(codes[0])
    read = [calls(code) for code in codes]
    monkeypatch.setattr(shell, "_file_script", lambda *_args, **_kwargs: "")
    added = [with_it - calls(code) for with_it, code in zip(read, codes, strict=True)]
    assert added[0] > 1_000, "the program was not read"
    # Four times the text. Work that grows with its square would take sixteen times as much.
    assert added[1] < 6 * added[0]


def test_text_that_doubles_itself_is_reported(judge: Callable[..., GuardrailHit | None]) -> None:
    doubled = "a0 = 'a' * 1\na1 = 'aaaaaaaaaaaaaaaa'\n"
    doubled += "".join(f"a{n + 1} = a{n} + a{n}\n" for n in range(1, 22))
    hit = judge(doubled + "os.rename(a22, 'x')")
    assert hit is not None and hit.target == "command too long to inspect"


def test_the_reading_stops_when_the_time_is_over() -> None:
    code = _IMPORTS + "os.remove(p)"
    assert _file_script(code, {}, time.monotonic() - 1) is None
    assert _file_script(code, {}, time.monotonic() + 60) is not None


def test_a_program_that_is_too_long_already_is_not_read_in_full_again(
    judge: Callable[..., GuardrailHit | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    read = 0

    class Counted(_CommandLiterals):
        def read(self, cost: int = 1) -> bool:
            nonlocal read
            read += cost
            return super().read(cost)

    monkeypatch.setattr(file_calls, "_CommandLiterals", Counted)
    long = "w = (" + "''," * 3_000 + ")\n" + "os.system(''.join(w))\n" * 3_000
    hit = judge(long + "os.remove(p)")
    assert hit is not None and hit.target == "command too long to inspect"
    assert read < 100_000  # An exhausted shared budget can skip this reading entirely.
    # One that only starts programs has nothing left to read.
    monkeypatch.setattr("petasos.guard.file_calls.ast.parse", None)
    assert _file_script(long, {}, asks=True) == ""


def test_names_sharing_one_literal_cost_linear_work(
    judge: Callable[..., GuardrailHit | None],
) -> None:
    def calls(size: int) -> int:
        code = " = ".join(f"n{i}" for i in range(size)) + " = [" + "'a'," * size + "]\n"
        code += "subprocess.run(n0)\nos.remove(n1[0])"
        made = 0

        def count(_frame: object, event: str, _arg: object) -> None:
            nonlocal made
            made += event in {"call", "c_call"}

        before = sys.getprofile()
        sys.setprofile(count)
        try:
            assert judge(code) is None
        finally:
            sys.setprofile(before)
        return made

    small, large = calls(100), calls(400)
    assert large < 6 * small, (small, large)


def test_file_reading_spends_the_recognition_budget() -> None:
    from petasos.guard.bounds import _Work

    code = _IMPORTS + "os.rename('notes', 'archive')\n" * 20
    words = _Work(words=10)
    assert _file_script(code, {}, work=words) is None
    assert words.spent
    paths = _Work(path_chars=10)
    assert _file_script(code, {}, work=paths) is None
    assert paths.spent


def test_expired_file_reading_does_no_preprocessing(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_preprocessing(*_args: object, **_kwargs: object) -> None:
        pytest.fail("preprocessing started after the deadline")

    monkeypatch.setattr(file_calls, "_import_names", no_preprocessing)
    assert _file_script(_IMPORTS + "os.remove(p)", {}, time.monotonic() - 1) is None
