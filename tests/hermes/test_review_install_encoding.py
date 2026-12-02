"""Invalid text files give the installer and scanner command a repair result."""

from pathlib import Path

import pytest

from petasos.hermes import install
from petasos.hermes.scanners_cmd import change_scanner
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.parametrize("operation", ["manifest", "dependency"])
def test_bad_plugin_text_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    home = tmp_path / "profile"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(home))
    target = home / "plugins" / "petasos"
    target.mkdir(parents=True)
    (target / "plugin.yaml").write_text("name: petasos\n")
    if operation == "manifest":
        (target / "plugin.yaml").write_bytes(b"name: petasos\n\xff")
        result = install.install_plugin(
            home,
            home_reason="explicit",
            dry_run=True,
            force=False,
            released=False,
            run=False,
            color=False,
        )
        text, code = result.text, result.exit_code
    else:
        (target / "pyproject.toml").write_bytes(b"dependencies = [\xff]\n")
        text, code = change_scanner(home, "presidio", present=True)
    assert code == 2
    assert "could not" in text.lower()
