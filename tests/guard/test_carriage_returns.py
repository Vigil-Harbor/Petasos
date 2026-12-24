"""Git Bash drops every carriage return from the text it runs."""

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
        "hermes config edit\r\necho x",
        "hermes config migrate\r\n",
        "hermes gateway restart\r\n",
        "hermes update\r\n--check",
        "hermes plugins \\\r\n disable petasos",
        "hermes \\\r\n plugins disable petasos",
        "hermes config \\\r\n set plugins.enabled x",
        "hermes config \\\r\r\n set plugins.enabled x",
        "her\rmes plugins dis\rable petasos",
        "rm @/con\rfig.yaml",
        "echo x > @/config\r.yaml",
        "rm \\\r\n @/config.yaml",
        "bash -c 'hermes \\\r\n plugins disable petasos'",
        "echo a\r\nhermes \\\r\n config edit\r\necho b",
        'S="$(printf x >> @/config.yaml)" hermes update --check\r\n',
        "hermes plugins \\\r\n  update\r\n",
        "hermes \\\r\n update \\\r\n --yes\r\n",
        "-q hermes --safe-mode",
        "ls\r\n-q hermes --safe-mode\r\n",
    ],
)
def test_a_carriage_return_does_not_hide_a_change(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "echo a\r\nls\r\n",
        "git status\r\ngit diff \\\r\n --stat\r\n",
        "hermes plugins list\r\n",
        "hermes plugins \\\r\n  list\r\n",
        "hermes update \\\r\n  --branch main \\\r\n  --check\r\n",
        "hermes plugins update \\\r\n  notes\r\n",
        "hermes update --check\r\n",
        "hermes update -y --check\r\n",
        "cat @/config.yaml\r\n",
        "printf 'x\\r\\n' > notes.txt",
    ],
)
def test_ordinary_windows_line_endings_do_not_ask(tmp_path: Path, command: str) -> None:
    assert _hit(tmp_path, command) is None
