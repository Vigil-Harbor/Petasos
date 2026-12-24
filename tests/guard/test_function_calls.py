"""A shell function that runs ``"$@"`` gets the answer of the command it is given."""

from pathlib import Path

import pytest

from petasos.guard import functions
from petasos.guard.guardrail import recognize
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface

_CHANGE = "hermes plugins disable petasos"
_TWICE = 'r() { "$@" || "$@"; }; '


def _hit(tmp_path: Path, command: str) -> GuardrailHit | None:
    """``@H`` stands for the Hermes home and ``CHANGE`` for a guardrail change."""
    home = tmp_path / "hermes"
    home.mkdir(exist_ok=True)
    config = str(home / "config.yaml")
    command = command.replace("@H", home.as_posix()).replace("CHANGE", _CHANGE)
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
        _TWICE + "r hermes update --check",
        _TWICE + "r hermes update --check; r hermes plugins list",
        _TWICE + "while ! r hermes update --check; do sleep 1; done",
        _TWICE + "cd src; r hermes plugins list",
        _TWICE + "r git commit -m 'hermes update docs'",
        'function r { "$@"; }\nr hermes update --check',
        'r() { local n=$1; shift; for i in 1 2; do "$@" && return 0; sleep "$n"; done; }\n'
        "r 5 hermes update --check || exit 1",
        'set -euo pipefail\nr() { echo run; "$@"; }\n'
        "if r hermes plugins list; then r hermes status > out.txt; fi",
        'a() { b "$@"; }; b() { "$@"; }; a hermes update --check',
        'hermes() { command hermes "$@"; }; hermes update --check',
        'hermes() { echo run; command hermes "$@"; }\nhermes update --check && echo ok',
    ],
)
def test_a_function_that_only_runs_an_ordinary_command_does_not_ask(
    tmp_path: Path, command: str
) -> None:
    assert _hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "command",
    [
        _TWICE + "r CHANGE",
        _TWICE + "r hermes update",
        _TWICE + "r hermes update # --check",
        _TWICE + "r hermes \\\n plugins disable petasos",
        _TWICE + "if r ls; then r CHANGE; fi",
        _TWICE + "cd @H; r ls; r rm config.yaml",
        _TWICE + "r sh -c 'CHANGE'",
        _TWICE + "echo 'CHANGE' > a.sh; r bash a.sh",
        "(" + _TWICE + "r CHANGE)",
        'r() { shift; "$@"; }; r x CHANGE',
        'r() { hermes plugins "$@"; }; r disable petasos',
        'r() { "$@" petasos; }; r hermes plugins disable',
        'r() { sudo "$@"; }; r CHANGE',
        'a() { b "$@"; }; b() { "$@"; }; a CHANGE',
        'hermes() { command hermes "$@"; }; CHANGE',
        'hermes() { command hermes "$@"; }; hermes update',
    ],
)
def test_a_change_handed_to_a_function_asks(tmp_path: Path, command: str) -> None:
    hit = _hit(tmp_path, command)
    assert hit is not None
    assert "cannot read" not in hit.target


@pytest.mark.parametrize(
    "command",
    [
        # The function is called by a name that is not written plainly.
        _TWICE + "r ls; r'' CHANGE",
        _TWICE + "x=r; $x CHANGE",
        _TWICE + "alias q=r; q CHANGE",
        _TWICE + "r ls; eval r'' CHANGE",
        _TWICE + "echo '; r CHANGE'; r'' CHANGE",
        _TWICE + "export -f r; bash -c \"r'' CHANGE\"",
        "set -a; " + _TWICE + "r ls; bash -c \"r'' CHANGE\"",
        # It calls itself, or what stands for ``command`` is not known.
        'hermes() { hermes "$@"; }; hermes update --check',
        'hermes() { x=command hermes "$@"; }; hermes update --check',
        'command() { "$@" --force; }; hermes() { command hermes "$@"; }; hermes update --check',
        # Its arguments are not only the words after its name.
        _TWICE + "echo CHANGE | r xargs",
        _TWICE + "printf 'plugins disable petasos' |& r xargs hermes",
        _TWICE + "printf 'plugins disable petasos' |\nr xargs hermes",
        _TWICE + "printf 'plugins disable petasos' > x; r xargs hermes > log < x",
        _TWICE + "r bash <<< 'CHANGE'",
        'r() { set -- hermes "$@"; "$@"; }; r plugins disable petasos',
        'r() { bash -c "$*"; }; r CHANGE',
        'r() { eval "$@"; }; r "CHANGE"',
        'r() { x=("$@"); "${x[@]}"; }; r CHANGE',
        'r() { "${@:2}"; }; r x CHANGE',
        'r() { echo "$@" | bash; }; r CHANGE',
    ],
)
def test_a_function_called_in_a_way_not_seen_whole_still_asks(
    tmp_path: Path, command: str
) -> None:
    assert _hit(tmp_path, command) is not None


def test_functions_that_call_each_other_twice_do_not_grow_without_end(tmp_path: Path) -> None:
    calls = [f'f{n}() {{ f{n + 1} "$@"; f{n + 1} "$@"; }}' for n in range(40)]
    assert _hit(tmp_path, "\n".join((*calls, 'f40() { "$@"; }', "f0 CHANGE"))) is not None


def test_a_script_of_many_functions_is_not_written_out(monkeypatch: pytest.MonkeyPatch) -> None:
    def parse(_text: str) -> None:
        raise AssertionError("the text was read")

    monkeypatch.setattr(functions, "_parse", parse)
    script = "\n".join(f'f{n}() {{ echo {n}; "$@"; }}' for n in range(300)) + "\nf0 make"
    assert functions.calls_written_out(script) is None
