"""A command substitution inside double quotes runs what it holds."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface


def _hit(tmp_path: Path, command: str) -> GuardrailHit | None:
    home = tmp_path / "hermes"
    config = str(home / "config.yaml")
    return recognize(
        "terminal",
        {"command": command.replace("@", home.as_posix())},
        protected=(config,),
        surface=hermes_surface((config,), roots=(str(home),)),
        package=(str(tmp_path / "pkg" / "petasos"),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(tmp_path / "work"),
    )


@pytest.mark.parametrize(
    "command",
    [
        'echo "$(hermes gateway restart)"',
        'echo "`hermes gateway restart`"',
        'echo "done: $(rm @/config.yaml)"',
        'STATUS="$(printf x >> @/config.yaml)" hermes update --check',
        'x="$(echo "$(hermes update)")"',
        '# don\'t stop\necho "$(hermes update)"',
        "echo 'it' \"$(hermes update)\"",
        "echo \"$(echo ')'; hermes update)\"",
        "bash -c 'echo \"$(hermes update)\"'",
        'echo "$(hermes update',
    ],
)
def test_a_quoted_substitution_is_judged(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        'echo "$(hermes update --check)"',
        'VERSION="$(pip show petasos | head -2)"; echo "$VERSION"',
        'DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"; cd "$DIR"',
        'COPY="$(cat @/config.yaml)"; echo "$COPY"',
        "echo '\"$(hermes update)\"'",
        'echo "\\$(hermes update)"',
        'git commit -m "$(cat message.txt)"',
        'test "$((1 + 2))" = 3',
    ],
)
def test_ordinary_quoted_substitutions_do_not_ask(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None
