"""Development installs cannot follow a plugin path outside their home."""

from pathlib import Path

import pytest

from petasos.hermes import install, wheel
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
        (home / "plugins").symlink_to(outside, target_is_directory=True)
        target = outside / "petasos"
        target.mkdir()
    else:
        (home / "plugins").mkdir()
        (home / "plugins" / "petasos").symlink_to(outside, target_is_directory=True)
        target = outside
    manifest = target / "plugin.yaml"
    manifest.write_text("name: petasos\n")
    source = tmp_path / wheel.wheel_filename()
    source.write_bytes(b"wheel stand-in")
    monkeypatch.setattr(wheel, "_existing_wheel", lambda: source)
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
