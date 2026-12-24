"""Development installs cannot follow a plugin path outside their home."""

from pathlib import Path

import pytest

from petasos.cli import main
from petasos.hermes import install, wheel
from tests.hermes.conftest import link_directory, write_plugin
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.parametrize("link_parent", [False, True])
def test_install_refuses_linked_plugin_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link_parent: bool
) -> None:
    home = tmp_path / "profile"
    home.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(home))
    outside = tmp_path / "outside"
    outside.mkdir()
    if link_parent:
        link_directory(home / "plugins", outside)
        target = outside / "petasos"
        target.mkdir()
    else:
        (home / "plugins").mkdir()
        link_directory(home / "plugins" / "petasos", outside)
        target = outside
    manifest = target / "plugin.yaml"
    manifest.write_text("name: petasos\n")
    source = tmp_path / wheel.wheel_filename()
    source.write_bytes(b"wheel stand-in")
    monkeypatch.setattr(wheel, "_wheel_bytes", lambda: (source.read_bytes(), ""))
    result = install.install_plugin(
        home,
        home_reason="explicit",
        dry_run=False,
        force=True,
        released=False,
        run=False,
        color=False,
    )
    assert result.exit_code == 2
    assert str(home / "plugins" / "petasos") in result.text
    assert manifest.read_text() == "name: petasos\n"
    assert list(target.iterdir()) == [manifest]


@pytest.mark.parametrize("flags", [("--home", "copy", "--profile", "work"), ("--home", "linked")])
def test_install_writes_nothing_through_a_linked_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], flags: tuple[str, ...]
) -> None:
    outside = tmp_path / "own" / "profiles" / "work"
    plugin = write_plugin(outside)
    (plugin / "plugin.yaml").write_text("name: petasos\n", encoding="utf-8")
    copy = tmp_path / "copy"
    link_directory(copy / "profiles" / "work", outside)
    places = {"copy": str(copy), "linked": str(copy / "profiles" / "work")}
    assert main(["hermes", "install", *(places.get(word, word) for word in flags)]) == 2
    said = capsys.readouterr()
    assert "Nothing was" in said.out + said.err and str(outside) in said.out + said.err
    assert (plugin / "plugin.yaml").read_text(encoding="utf-8") == "name: petasos\n"
    assert not (copy / "petasos-wheels").exists()
