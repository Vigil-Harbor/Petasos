"""Regression for PET-326: secrets are read through Hermes's secret-scope routes only."""

from __future__ import annotations

import base64
import logging
import sys
import types
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from petasos.config import Settings, resolve
from petasos.hermes import host
from petasos.hermes.dashboard.scope import load_home
from petasos.hermes.doctor_settings import secret_checks
from petasos.hermes.settings import HermesSettings, write_settings
from petasos.scanners import credentials
from tests.hermes.test_settings import _Store

_SECRET = base64.b64encode(b"0123456789abcdef").decode()


def _unscoped(module: Any) -> Any:
    def get_secret(name: str, default: str | None = None) -> str | None:
        raise module.UnscopedSecretError(name)

    return get_secret


def _builder(found: dict[str, dict[str, str]], seen: list[Path]) -> Any:
    def build(hermes_home: Path) -> dict[str, str]:
        seen.append(Path(hermes_home))
        return dict(found.get(str(Path(hermes_home)), {}))

    return build


def test_named_profile_reads_the_builder_once(tmp_path: Path, secret_scope: Any) -> None:
    """1. Dashboard and doctor read a named profile through Hermes's builder."""
    seen: list[Path] = []
    found = {str(tmp_path): {"PETASOS_SESSION_SECRET": _SECRET, "PETASOS_HASH_KEY": "k"}}
    secret_scope.build_profile_secret_scope = _builder(found, seen)
    state = load_home(tmp_path)
    assert state.secrets == {"session_secret": "set", "hash_key": "set"}
    assert state.spool_key is not None
    assert seen == [tmp_path]
    session, hashed, states = secret_checks(tmp_path, None)
    assert (session.status, hashed.status) == ("ok", "ok")
    assert states == {"session_secret": "set", "hash_key": "set"}
    assert seen == [tmp_path, tmp_path]


def test_active_profile_uses_get_secret(secret_scope: Any) -> None:
    """2. The active profile reads get_secret; empty is unset; bad base64 is invalid."""
    values = {"PETASOS_SESSION_SECRET": "not base64!", "PETASOS_HASH_KEY": "   "}
    secret_scope.get_secret = lambda name, default=None: values.get(name, default)
    secret_scope.build_profile_secret_scope = lambda hermes_home: {}
    snapshot = HermesSettings(_Store())()
    assert snapshot.error is None
    assert snapshot.secrets.hash_key is None
    assert snapshot.secrets.session_secret is None
    assert snapshot.secret_invalid is True


def test_unscoped_multiplex_read_falls_back_to_the_registration_home(
    tmp_path: Path, secret_scope: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """3. No bound scope under multiplexing: the registration home's mapping, no error."""
    from petasos.enforce import Enforcer

    seen: list[Path] = []
    home = Path(sys.modules["petasos.hermes.home"].resolve_hermes_config_path().path.parent)
    found = {str(home): {"PETASOS_SESSION_SECRET": _SECRET, "PETASOS_HASH_KEY": "k"}}
    secret_scope.build_profile_secret_scope = _builder(found, seen)
    secret_scope.get_secret = _unscoped(secret_scope)
    store = _Store({"level": "strict"})
    source = HermesSettings(store)
    snapshot = source()
    assert snapshot.error is None
    assert snapshot.config == resolve(Settings(level="strict")).config
    assert snapshot.secrets.hash_key == "k"
    assert snapshot.secrets.session_secret == base64.b64decode(_SECRET)
    # Both names share one mapping per read.
    assert seen == [home]
    with caplog.at_level(logging.WARNING), closing(Enforcer(source, registry=())) as enforcer:
        enforcer.start()
        assert enforcer.settle()
        assert enforcer.status().armed
    assert not [r for r in caplog.records if "PETASOS_RELOAD_FAILED" in r.getMessage()]


def test_bound_scope_result_stands_under_multiplexing(secret_scope: Any) -> None:
    """3. A bound scope's answer is used, even when it has no value."""
    secret_scope.get_secret = lambda name, default=None: None
    secret_scope.build_profile_secret_scope = lambda hermes_home: pytest.fail("fallback read")
    snapshot = HermesSettings(_Store())()
    assert snapshot.secrets.hash_key is None


def test_only_the_named_secrets_of_a_profile_are_kept(tmp_path: Path, secret_scope: Any) -> None:
    """Hermes hands over the whole profile, provider keys included."""
    everything = {"PETASOS_HASH_KEY": "k", "SOME_PROVIDER_KEY": "p", "HF_TOKEN": "t"}
    secret_scope.build_profile_secret_scope = lambda hermes_home: everything
    names = ("PETASOS_SESSION_SECRET", "PETASOS_HASH_KEY")
    assert host.profile_secrets(tmp_path, names) == {"PETASOS_HASH_KEY": "k"}


def test_unavailable_route_warns_in_doctor(tmp_path: Path, secret_scope: Any) -> None:
    """4. Doctor says the check could not run; it does not report unset."""

    def broken(hermes_home: Path) -> dict[str, str]:
        raise RuntimeError("unavailable")

    secret_scope.build_profile_secret_scope = broken
    session, hashed, states = secret_checks(tmp_path, None)
    assert session.status == hashed.status == "warn"
    assert "was not checked" in session.summary and "was not checked" in hashed.summary
    assert session.summary != hashed.summary
    assert states == {"session_secret": "unknown", "hash_key": "unknown"}


def test_prepare_child_gets_only_the_named_profiles_token(
    tmp_path: Path, secret_scope: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """7. Inside use_home(B) the child gets B's HF_TOKEN, or no token name at all."""
    import json
    import subprocess

    from petasos.hermes.doctor_support import use_home
    from petasos.hermes.environment import Runtime
    from petasos.hermes.scanner_setup import prepare_in_runtime
    from petasos.scanners.registry import spec_for

    other = tmp_path / "b"
    other.mkdir()
    found: dict[str, dict[str, str]] = {str(other): {"HF_TOKEN": "token-b"}}
    seen: list[Path] = []
    secret_scope.build_profile_secret_scope = _builder(found, seen)
    secret_scope.get_secret = lambda *args: pytest.fail("read_secret was called")
    monkeypatch.setenv("HF_TOKEN", "process-token")
    monkeypatch.setenv("HUGGING_FACE_HUB_TOKEN", "process-token")
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(tmp_path / "py")
    )
    envs: list[dict[str, str]] = []

    def child(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        envs.append(dict(kwargs["env"]))
        return subprocess.CompletedProcess(
            argv, 0, json.dumps({"state": "ready", "sentence": "ok"})
        )

    monkeypatch.setattr("petasos.hermes.scanner_setup.subprocess.run", child)
    spec = spec_for("prompt_guard")
    assert spec is not None
    with use_home(other):
        assert prepare_in_runtime(other, spec).ready
    assert envs[-1]["HF_TOKEN"] == "token-b"
    assert "HUGGING_FACE_HUB_TOKEN" not in envs[-1]
    found[str(other)] = {}
    with use_home(other):
        assert prepare_in_runtime(other, spec).ready
    assert "HF_TOKEN" not in envs[-1]
    assert "HUGGING_FACE_HUB_TOKEN" not in envs[-1]
    assert seen == [other, other]


@pytest.mark.parametrize("endpoint", ["http://mirror.example", "https://mirror.example/"])
def test_prepare_child_never_sends_the_stored_token_to_a_mirror(
    tmp_path: Path, secret_scope: Any, monkeypatch: pytest.MonkeyPatch, endpoint: str
) -> None:
    """The stored HF_TOKEN goes only to the Hub; a mirror gets a sentence instead."""
    import json
    import subprocess

    from petasos.hermes.environment import Runtime
    from petasos.hermes.scanner_setup import prepare_in_runtime
    from petasos.scanners.registry import spec_for

    secret_scope.build_profile_secret_scope = _builder({str(tmp_path): {"HF_TOKEN": "t"}}, [])
    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(tmp_path / "py")
    )
    envs: list[dict[str, str]] = []

    def child(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        envs.append(dict(kwargs["env"]))
        state = "ready" if "HF_TOKEN" in kwargs["env"] else "needs_token"
        return subprocess.CompletedProcess(
            argv, 0 if state == "ready" else 2, json.dumps({"state": state, "sentence": "x"})
        )

    monkeypatch.setattr("petasos.hermes.scanner_setup.subprocess.run", child)
    spec = spec_for("prompt_guard")
    assert spec is not None
    result = prepare_in_runtime(tmp_path, spec, env={"HF_ENDPOINT": endpoint})
    assert "HF_TOKEN" not in envs[-1]
    assert result.state == "needs_token"
    assert "mirror.example" in result.sentence and "unset HF_ENDPOINT" in result.sentence
    hub = prepare_in_runtime(tmp_path, spec, env={"HF_ENDPOINT": "https://huggingface.co/"})
    assert envs[-1]["HF_TOKEN"] == "t" and hub.ready


def test_token_name_follows_the_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rejection names the variable the active reader reads, not a matching value."""
    from petasos.scanners import credentials

    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setenv("HUGGING_FACE_HUB_TOKEN", "same")
    assert credentials.token_name() == "HUGGING_FACE_HUB_TOKEN"
    # conftest restores the default reader after each test.
    credentials.install_token_reader(lambda: "same")
    assert credentials.token_name() == "HF_TOKEN"


def test_hf_token_writes_to_its_own_env_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """8. hf_token goes to HF_TOKEN, never to the hash key."""
    written: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "petasos.hermes.settings.save_env", lambda name, value: written.append((name, value))
    )
    write_settings({"hf_token": "t"}, plugin_dir=Path("unused"))
    assert written == [("HF_TOKEN", "t")]


def _serve(module: Any, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hermes runs ``home`` itself: no bound scope, and no other profile routed here."""
    constants = types.ModuleType("hermes_constants")
    constants.get_process_hermes_home = lambda: home  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hermes_constants", constants)
    module.current_secret_scope_home = lambda: None
    module.serves_routed_profile = lambda: False


def test_the_profile_hermes_serves_is_never_read_in_bulk(
    tmp_path: Path, secret_scope: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole mapping holds provider keys, which Petasos has no use for."""
    _serve(secret_scope, tmp_path, monkeypatch)
    secret_scope.build_profile_secret_scope = lambda hermes_home: pytest.fail("bulk read")
    asked: list[str] = []

    def get_secret(name: str, default: str | None = None) -> str | None:
        asked.append(name)
        return {"PETASOS_HASH_KEY": "k", "SOME_PROVIDER_KEY": "p"}.get(name, default)

    secret_scope.get_secret = get_secret
    assert load_home(tmp_path).secrets == {"session_secret": "unset", "hash_key": "set"}
    assert secret_checks(tmp_path, None)[2] == {"session_secret": "unset", "hash_key": "set"}
    assert HermesSettings(_Store())().secrets.hash_key == "k"
    assert set(asked) == {"PETASOS_SESSION_SECRET", "PETASOS_HASH_KEY"}


def test_a_bound_scope_answers_only_for_its_own_profile(
    tmp_path: Path, secret_scope: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other"
    _serve(secret_scope, tmp_path, monkeypatch)
    secret_scope.current_secret_scope_home = lambda: str(other)
    secret_scope.get_secret = lambda name, default=None: "bound"
    secret_scope.build_profile_secret_scope = lambda hermes_home: {"PETASOS_HASH_KEY": "built"}
    names = ("PETASOS_HASH_KEY",)
    assert host.profile_secrets(other, names) == {"PETASOS_HASH_KEY": "bound"}
    assert host.profile_secrets(tmp_path, names) == {"PETASOS_HASH_KEY": "built"}


def test_an_unreadable_env_file_is_not_an_empty_one(
    tmp_path: Path, secret_scope: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("", encoding="utf-8")
    secret_scope.build_profile_secret_scope = lambda hermes_home: {}
    assert secret_checks(tmp_path, None)[2]["hash_key"] == "unset"
    monkeypatch.setattr("petasos.hermes.host.os.access", lambda path, mode: False)
    assert secret_checks(tmp_path, None)[2]["hash_key"] == "unknown"


def test_no_hermes_module_gives_settings_with_empty_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """15. Without agent.secret_scope the four settings load and the secrets are empty."""
    monkeypatch.setitem(sys.modules, "agent.secret_scope", None)
    snapshot = HermesSettings(_Store({"level": "strict"}))()
    assert snapshot.error is None
    assert snapshot.config == resolve(Settings(level="strict")).config
    assert snapshot.secrets.session_secret is None
    assert snapshot.secrets.hash_key is None
    assert host.profile_secrets(Path("."), ("PETASOS_HASH_KEY",)) is None


def test_fallback_home_is_captured_at_construction(
    tmp_path: Path, secret_scope: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """16. A later home override never redirects the fallback to another profile."""
    from petasos.hermes.doctor_support import use_home

    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    seen: list[Path] = []
    found = {str(first): {"PETASOS_HASH_KEY": "a"}, str(second): {"PETASOS_HASH_KEY": "b"}}
    secret_scope.build_profile_secret_scope = _builder(found, seen)
    secret_scope.get_secret = _unscoped(secret_scope)
    with use_home(first):
        source = HermesSettings(_Store())
    with use_home(second):
        snapshot = source()
    assert snapshot.secrets.hash_key == "a"
    assert seen == [first]


def test_hermes_reader_reads_only_the_declared_name(secret_scope: Any) -> None:
    """19. The Hermes reader asks for HF_TOKEN only."""
    scope = {"HUGGING_FACE_HUB_TOKEN": "t"}
    asked: list[str] = []

    def get_secret(name: str, default: str | None = None) -> str | None:
        asked.append(name)
        return scope.get(name, default)

    secret_scope.get_secret = get_secret
    credentials.install_token_reader(host.hermes_token)
    assert credentials.hf_token() is None
    assert asked == ["HF_TOKEN"]
    scope["HF_TOKEN"] = " t2 "
    assert credentials.hf_token() == "t2"


def test_unscoped_token_read_is_no_token(secret_scope: Any) -> None:
    """7. A token read on a thread with no scope becomes no token, not an error."""
    secret_scope.get_secret = _unscoped(secret_scope)
    credentials.install_token_reader(host.hermes_token)
    assert credentials.hf_token() is None


def test_register_installs_the_hermes_reader(secret_scope: Any) -> None:
    """Registering twice leaves the same Hermes reader installed."""
    from petasos.hermes import plugin

    class _Ctx:
        def __init__(self) -> None:
            self.hooks: dict[str, list[object]] = {}

        def get_config(self, key: str, default: object = None) -> object:
            return default

        def register_hook(self, name: str, handler: object) -> None:
            self.hooks.setdefault(name, []).append(handler)

    try:
        plugin.register(_Ctx())
        assert credentials._reader is host.hermes_token
        plugin.register(_Ctx())
        assert credentials._reader is host.hermes_token
    finally:
        plugin.close()


def test_dashboard_router_never_reaches_the_env_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """13. Building the dashboard router without register reads no token."""
    from petasos.hermes.dashboard import router

    monkeypatch.setattr(credentials, "_reader", lambda: pytest.fail("token read"))
    assert router.build_router() is not None
    assert credentials._reader is not host.hermes_token
