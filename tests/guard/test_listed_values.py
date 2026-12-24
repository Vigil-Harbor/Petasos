"""A value from a list or a call is read where the command uses it.

Each form is given a folder above the Hermes home. The line that lists or passes it
says nothing about the home, so only the command that uses it can ask.
"""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface


def _hit(tmp_path: Path, command: str) -> GuardrailHit | None:
    """``ABOVE`` stands for a folder that holds the Hermes home, ``PACKAGE`` for Petasos's."""
    home = tmp_path / "data" / "deep" / "hermes"
    (home / "plugins" / "petasos").mkdir(parents=True, exist_ok=True)
    package = tmp_path / "env" / "lib" / "petasos"
    package.mkdir(parents=True, exist_ok=True)
    protected = (str(home / "config.yaml"), str(home / "plugins" / "petasos"))
    command = command.replace("ABOVE", (tmp_path / "data").as_posix())
    return recognize(
        "terminal",
        {"command": command.replace("PACKAGE", (tmp_path / "env").as_posix())},
        protected=protected,
        surface=hermes_surface(protected, roots=(str(home),)),
        package=(str(package),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path / "account")},
        cwd=str(tmp_path / "work"),
    )


_LOOPS = [
    'for d in a ABOVE; do rm -rf "$d"; done',
    'for d in ABOVE b; do echo done; rm -rf "$d"; done; ls',
    'for d in ABOVE b; do # ; done\nrm -rf "$d"; done; ls',
    "for d in ABOVE b; do for e in 1 2; do ls; done; rm -rf $d; done; ls",
    "for d in a b; do for e in c ABOVE; do rm -rf $e; done; done",
    'for d in a \\\n  "ABOVE"\ndo\nrm -rf ${d}\ndone',
    'for d in a ABOVE; do sh -c "rm -rf $d"; done',
    "for d in ABOVE b; do cd $d; rm -rf deep; done",
    "for d in ABOVE/notes b; do rm -rf $d/..; done",
    'D="a ABOVE"; for d in $D; do rm -rf $d; done',
    "for d in $(echo a ABOVE); do rm -rf $d; done",
    "for d in a ABOVE; do :; done; rm -rf $d",
    "for d in a PACKAGE; do rm -rf $d; done",
    "select d in a ABOVE; do rm -rf $d; done",
]
_CALLS = [
    'f() { rm -rf "$1"; }; f ABOVE',
    'f() { rm -rf "$2"; }; f a ABOVE',
    'f() { rm -rf "$@"; }; f a ABOVE',
    'f() { rm -rf "${1%/}"; }; f ABOVE/',
    'f() { local d=$1; shift; mv "$d" "$1"; }; f ABOVE /tmp/x',
    'f() { shift; rm -rf "$1"; }; f a ABOVE',
    'f() { for d; do rm -rf "$d"; done; }; f a ABOVE',
    'f() ( rm -rf "$1" ); f ABOVE',
    'function f {\n  # it\'s here\n  rm -rf "$1"\n}\nif true; then f ABOVE; fi',
    'g() { rm -rf "$1"; }; f() { g "$1"; }; f ABOVE',
    'f() { rm -rf "$1"; }; for d in a ABOVE; do f "$d"; done',
    'f() { rm -rf "$1"; }; f ABOVE; f() { ls; }',
    'f() { "$@"; }; f rm -rf ABOVE',
    "sh -c 'rm -rf \"$1\"' _ ABOVE",
    'set -- a ABOVE; for d; do rm -rf "$d"; done',
]
_HELD = [
    'A=(a ABOVE); rm -rf "${A[@]}"',
    "A=(a); A+=(ABOVE); rm -rf ${A[1]}",
    'A=(a); A=("${A[@]}" ABOVE); rm -rf "${A[@]}"',
    'A[0]=ABOVE; rm -rf "${A[0]}"',
    'declare -A M=([x]=ABOVE); rm -rf "${M[x]}"',
    'A=(a ABOVE); for i in 0 1; do rm -rf "${A[$i]}"; done',
    "read -r d <<< ABOVE; rm -rf $d",
    "printf '%s\\n' a ABOVE | while read -r d; do rm -rf \"$d\"; done",
    "while read d; do rm -rf $d; done <<END\nABOVE\nEND",
    'mapfile -t A <<< ABOVE; rm -rf "${A[@]}"',
]
_POWERSHELL = [
    '$d = "ABOVE"; Remove-Item -Recurse $d',
    '$d = "ABOVE"; $e = "$d/x/.."; Remove-Item -Recurse "$e"',
    '$l = @("a", "ABOVE"); foreach ($d in $l) { Remove-Item -Recurse $d }',
    'foreach ($d in "a", "ABOVE") { Remove-Item -Recurse $d }',
    '"a", "ABOVE" | ForEach-Object { Remove-Item -Recurse $_ }',
    "function f($d) { Remove-Item -Recurse $d }; f ABOVE",
    "function f { param($d) Remove-Item -Recurse $d }; f -d ABOVE",
    "function f { Remove-Item -Recurse $args }; f ABOVE",
    'if (1) { Remove-Item -Recurse "ABOVE" }',
]


@pytest.mark.parametrize("command", [*_LOOPS, *_CALLS, *_HELD])
def test_a_shell_command_is_read_with_the_values_it_is_given(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize("command", [*_LOOPS, *_CALLS, *_HELD])
def test_the_same_command_on_another_folder_does_not_ask(tmp_path: Path, command: str) -> None:
    other = (tmp_path / "work" / "build").as_posix()
    # ``deep`` and ``..`` name the way back to the home only below or above it.
    command = command.replace("ABOVE", other).replace("PACKAGE", other)
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize("script", _POWERSHELL)
def test_a_powershell_script_is_read_with_the_values_it_sets(tmp_path: Path, script: str) -> None:
    assert _hit(tmp_path, f"pwsh -c '{script}'") is not None
    other = (tmp_path / "work" / "build").as_posix()
    assert _hit(tmp_path, f"pwsh -c '{script.replace('ABOVE', other)}'") is None


@pytest.mark.parametrize(
    "command",
    [
        'for d in a ABOVE; do ls "$d"; done',
        'for d in a ABOVE; do du -sh "$d"; done; rm -rf node_modules',
        'for d in ABOVE; do rm -rf "$d/tmp"; done',
        "for d in ABOVE; do cd $d; rm -rf build; done",
        "for d in a b; do rm -rf $d; done; ls ABOVE",
        "for f in $(find ABOVE -name '*.pyc'); do rm $f; done",
        "find ABOVE -name '*.pyc' | while read f; do rm \"$f\"; done",
        "echo ABOVE; ls | tee log; read -r f < list; rm $f",
        'f() { ls "$1"; }; f ABOVE',
        'f() { rm -rf "$1"; }; f build; ls ABOVE',
        'f() { rm -rf "$1/build"; }; f ABOVE',
        'f() { mkdir -p "$1" && cd "$1"; }; f ABOVE',
        'g() { rm -rf "$1"; }; f() { ls "$1"; }; g build; f ABOVE',
        'A=(a ABOVE); ls "${A[@]}"; rm -rf build',
        'args=(-x); args=("${args[@]}" -y); make "${args[@]}"',
        "A=(${B[@]} x); B=(${A[@]} y); ls ${A[@]}",
        'IFS=, read -r a b <<< "$row"; echo "$a"',
        "pwsh -c '$d = \"ABOVE\"; Get-ChildItem $d'",
        'pwsh -c \'$d = "ABOVE"; Remove-Item "$d/tmp"\'',
    ],
)
def test_a_command_that_leaves_the_folder_alone_does_not_ask(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "cd ..; for f in " + " ".join(f"src/m{n}*.py" for n in range(300)) + "; do cat $f; done",
        "".join(f"for d in ABOVE ABOVE/deep ~ {n}; do ls $d; done; " for n in range(20)),
        "for a in ~ /; do for b in ~ /; do for c in ~ /; do ls $a $b $c; done; done; done",
        "".join(f"f{n}() {{ echo $1; }}\n" for n in range(100))
        + "\n".join(f"f{n} ABOVE" for n in range(100)),
    ],
    ids=["many words", "many loops", "loops in loops", "many functions"],
)
def test_a_long_ordinary_script_is_read_to_its_end(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "f() { f $1; f $1; }; f ABOVE",
        "".join(f"f{n}() {{ f{n + 1} $1; f{n + 1} $1; }}; " for n in range(30)) + "f0 ABOVE",
        "".join(f"for v{n} in / ~ ABOVE; do " for n in range(8))
        + "ls "
        + "".join(f"$v{n} " for n in range(8))
        + "; done" * 8,
    ],
    ids=["calls itself", "doubles", "loops in loops"],
)
def test_a_text_that_grows_without_end_is_a_question(tmp_path: Path, command: str) -> None:
    hit = _hit(tmp_path, command)
    assert hit is not None and hit.kind == "unread"
