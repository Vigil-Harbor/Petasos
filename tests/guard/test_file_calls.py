"""A Python program's file calls are judged as the commands they stand for."""

from __future__ import annotations

import shlex
import time
from typing import TYPE_CHECKING

import pytest

from petasos.guard import file_calls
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
        text = _IMPORTS + code.replace("@", tmp_path.as_posix())
        return recognize(
            tool,
            {"code": text}
            if tool != "terminal"
            else {"command": f"python3 -c {shlex.quote(text)}"},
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
    ],
)
def test_ordinary_file_calls_stay_quiet(
    judge: Callable[..., GuardrailHit | None], code: str, tool: str
) -> None:
    assert judge(code, tool) is None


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
    monkeypatch: pytest.MonkeyPatch, make: Callable[[int], str]
) -> None:
    """Counted, not timed: the reads made and the characters kept."""
    made: list[_CommandLiterals] = []

    class Counted(_CommandLiterals):
        def __init__(self, *args: object) -> None:
            super().__init__(*args)  # type: ignore[arg-type]
            made.append(self)

    monkeypatch.setattr(file_calls, "_CommandLiterals", Counted)
    costs = []
    for count in (50, 200, 800):
        script = _file_script(_IMPORTS + make(count), {})
        fresh = _CommandLiterals({})
        costs.append(
            fresh.work - made[-1].work + fresh.remaining - made[-1].remaining + len(script or "")
        )
    assert costs[1] <= 5 * costs[0] and costs[2] <= 5 * costs[1], costs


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
    hit = judge("w = (" + "''," * 3_000 + ")\n" + "os.system(''.join(w))\n" * 3_000)
    assert hit is not None and hit.target == "command too long to inspect"
    assert 0 < read < 100_000
