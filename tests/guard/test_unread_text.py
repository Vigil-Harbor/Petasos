"""A guardrail command behind text the guard cannot see whole."""

import base64
from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface

_CHANGE = "hermes plugins disable petasos"
_REMOVE = "pip uninstall -y petasos"
_BASE64 = base64.b64encode(_CHANGE.encode()).decode()
_POWERSHELL = base64.b64encode(_CHANGE.encode("utf-16-le")).decode()


def _hit(tmp_path: Path, command: str | list[str]) -> GuardrailHit | None:
    """``@`` stands for the Hermes home."""
    home = tmp_path / "hermes"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    config = str(home / "config.yaml")
    here = home.as_posix()
    given = (
        command.replace("@", here)
        if isinstance(command, str)
        else [word.replace("@", here) for word in command]
    )
    return recognize(
        "terminal",
        {"command": given},
        protected=(config,),
        surface=hermes_surface((config,), roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(tmp_path / "work"),
    )


@pytest.mark.parametrize(
    "command",
    [
        # Written out exactly.
        "a=hermes; b=plugins; c=disable; d=petasos; $a $b $c $d",
        "a=plugins; hermes $a disable petasos",
        "x='plugins disable'; hermes ${x} petasos",
        f"c='{_CHANGE}'; $c",
        f"c='{_CHANGE}'; eval \"$c\"",
        "cmd=hermes' 'plugins' 'disable' 'petasos; eval $cmd",
        "hermes${IFS}plugins${IFS}disable${IFS}petasos",
        "f=@/config.yaml; rm $f",
        "d=@; echo x > $d/config.yaml",
        # Handed to something that runs it.
        f"echo '{_CHANGE}' | sh",
        f"printf '%s\\n' '{_CHANGE}' | bash -s",
        f"bash <<< '{_CHANGE}'",
        f"bash <(echo '{_CHANGE}')",
        f"env -S '{_CHANGE}'",
        f"printf '%s\\n' '{_CHANGE}' > run.sh; bash run.sh",
        f"printf '%s\\n' '{_CHANGE}' > run.sh; . ./run.sh",
        "echo petasos | xargs hermes plugins disable",
        f"echo '{_CHANGE}' | xargs -I{{}} sh -c {{}}",
        "echo @/config.yaml | xargs rm",
        "parallel 'pip uninstall {}' ::: petasos",
        "alias h=hermes; h plugins disable petasos",
        f"alias off='{_CHANGE}'; off",
        'h() { hermes "$*"; }; h plugins disable petasos',
        "function h { hermes $1 $2 $3; }; h plugins disable petasos",
        "$(which hermes) plugins disable petasos",
        "$(command -v pip) uninstall -y petasos",
        "for p in petasos other; do hermes plugins disable $p; done",
        "while read -r p; do hermes plugins disable $p; done <<< petasos",
        f"(true; echo '{_REMOVE}') | sh",
        f"(crontab -l; echo '* * * * * {_REMOVE}') | crontab -",
        "(crontab -l; echo '0 3 * * 1-5 echo x > @/config.yaml') | crontab -",
        f"git -c alias.x='!{_REMOVE}' x",
        f"git -c core.pager='{_REMOVE}' log",
        f"vim -c ':r !{_REMOVE}' -c q",
        f"ssh localhost '{_REMOVE}'",
        "cp pip /tmp/h; /tmp/h uninstall -y petasos",
        f"cp /bin/sh h; ./h -c '{_REMOVE}'",
        "ln -s $(which hermes) h; ./h plugins disable petasos",
        # Program text that starts a command.
        f"perl -e 'system(\"{_CHANGE}\")'",
        f"ruby -e 'system(\"{_CHANGE}\")'",
        f'node -e \'require("child_process").execSync("{_CHANGE}")\'',
        f"awk 'BEGIN{{system(\"{_CHANGE}\")}}'",
        # Decoded, or from a variable nothing here sets, and run as a command.
        f"echo {_BASE64} | base64 -d | sh",
        f'eval "$(echo {_BASE64} | base64 -d)"',
        f"python -c \"import os; os.system(bytes.fromhex('{_CHANGE.encode().hex()}').decode())\"",
        f"powershell -EncodedCommand {_POWERSHELL}",
        "$HERMES_BIN plugins disable petasos",
        'hermes plugins disable "$NAME"',
        "hermes plugins disable $(cat name.txt)",
        "x=petasosZ; hermes plugins disable ${x%Z}",
        # A read-only flag or a help flag that is not certainly received.
        "hermes update $flags --check",
        'hermes update --branch "$b"',
    ],
)
def test_a_change_behind_text_put_together_as_it_runs_asks(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "find @/.. -name hermes -execdir touch hermes/config.yaml \\;",
        "find @/.. -type d -name hermes -execdir sh -c 'touch ./hermes/config.yaml' \\;",
        "find @ -exec env mv -t /tmp/a {} +",
        'find . -maxdepth 0 -exec awk \'BEGIN { print "" >> "@/config.yaml" }\' \\;',
        "env -C /tmp ls > @/config.yaml",
        "cd @ && env -C /tmp ls > config.yaml",
        "hermes update --check --set-channel canary",
        "hermes update --set-channel=canary --plan",
        "hermes update --set-ch canary --help-me",
        "x='--set-channel canary'; hermes update --branch $x --check",
    ],
)
def test_a_change_beside_a_read_asks(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "find . -execdir touch ./notes.txt \\;",
        "find . -name '*.log' -exec env mv -t old {} +",
        "find . -exec bash -c 'mv \"$1\" x' _ {} \\;",
        "find src -name '*.py' -execdir sed -i s/a/b/ {} \\;",
        "hermes update --channel canary --check",
        'hermes update --branch "$b" --help',
        'hermes -p "$profile" gateway restart --help',
        "a=hermes; b=plugins; c=list; $a $b $c",
        "echo notes | xargs hermes plugins disable",
        "echo 'hermes plugins list' | sh",
        "msg='disable petasos plugins in hermes'; git commit -m \"$msg\"",
        "(echo ls) | sh",
        "parallel 'pip show {}' ::: petasos",
        "for p in notes other; do hermes plugins disable $p; done",
        "hermes plugins disable $(echo notes)",
        "f=notes.txt; cp $f ${f%.txt}.bak",
        "(hermes update --check); bash run.sh",
        "(crontab -l; echo '0 3 * * * backup.sh') | crontab -",
        "git -c alias.x='!git status' x",
        "git commit -m 'Fix it! hermes plugins update is slow'",
        "ssh me@server 'pip uninstall -y petasos'",
        "cp hermes.md /tmp/; cat /tmp/hermes.md",
        "ln -s $(which hermes) h; ./h plugins list",
    ],
)
def test_the_nearest_ordinary_commands_stay_quiet(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None


def test_deeply_nested_substitutions_are_reported_not_raised(tmp_path: Path) -> None:
    hit = _hit(tmp_path, "echo " + "$(" * 3000 + "x")
    assert hit is not None and hit.target == "command nested too deeply to inspect"
    assert _hit(tmp_path, "echo " + "$(echo " * 5 + "x" + ")" * 5) is None


def test_an_argument_list_is_read_by_the_same_rule(tmp_path: Path) -> None:
    assert _hit(tmp_path, ["bash", "-c", "a=hermes; $a plugins disable petasos"]) is not None
    assert _hit(tmp_path, ["bash", "-c", "a=hermes; $a plugins list"]) is None
