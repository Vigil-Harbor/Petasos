"""Damaged input and disappearing records produce useful results."""

import json
from pathlib import Path

import pytest

from petasos.hermes.commands import main
from petasos.hermes.environment import runtime_python
from petasos.hermes.home import resolve_active_profile_dir
from petasos.hermes.migrate_cmd import migrate_profile
from petasos.hermes.target import resolve_target
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.parametrize("failure", ["encoding", "disappeared"])
def test_environment_search_skips_unreadable_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    home = tmp_path / "profile"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(home))
    installs = home / "installs"
    records = []
    for name in ("older", "newer"):
        root = installs / name
        python = root / "venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.touch()
        record = root / "facts.json"
        record.write_text(
            json.dumps({"packages": {"venv": {"environment": str(python.parent.parent)}}})
        )
        records.append(record)
    if failure == "encoding":
        records[-1].write_bytes(b"\xff")
    else:
        real_is_file = Path.is_file

        def remove_after_probe(path: Path) -> bool:
            result = real_is_file(path)
            if path == records[-1] and result:
                path.unlink()
            return result

        monkeypatch.setattr(Path, "is_file", remove_after_probe)
    runtime = runtime_python(home)
    assert runtime is not None
    assert runtime.python == installs / "older" / "venv" / "bin" / "python"


@pytest.mark.parametrize("via_environment", [False, True])
def test_unresolvable_home_is_a_cli_input_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, via_environment: bool
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", "~missing-account/profile")

    def unavailable(path: Path) -> Path:
        raise RuntimeError("home lookup failed")

    monkeypatch.setattr(Path, "expanduser", unavailable)
    with pytest.raises(ValueError, match="home"):
        resolve_target(home=None if via_environment else str(tmp_path), profile=None)
    assert main(["hermes", "install", "--home", str(tmp_path)]) == 2


@pytest.mark.parametrize("failure", ["nul", "permissions"])
def test_active_profile_resolution_falls_back_on_bad_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "active_profile").write_text("bad\x00profile" if failure == "nul" else "ops")
    if failure == "permissions":
        real_is_dir = Path.is_dir

        def unreadable(path: Path) -> bool:
            if path == tmp_path / "profiles" / "ops":
                raise PermissionError("profile directory is unreadable")
            return real_is_dir(path)

        monkeypatch.setattr(Path, "is_dir", unreadable)
    selected, warning = resolve_active_profile_dir(tmp_path)
    assert selected is None
    assert warning is not None


@pytest.mark.parametrize("data", [b"petasos: strict\n", b"petasos: [a, b]\n", b"petasos: \xff\n"])
def test_migrate_refuses_invalid_section_or_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: bytes
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    path = tmp_path / "config.yaml"
    path.write_bytes(data)
    result = migrate_profile(tmp_path, home_reason="explicit", write=False, proceed=False)
    assert result.exit_code == 2
    assert result.wrote is False
    assert "No old petasos:" not in result.text
    assert path.read_bytes() == data
