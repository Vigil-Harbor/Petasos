"""Dashboard routes refuse unverifiable inputs and keep damaged profiles readable."""

from __future__ import annotations

import asyncio
import re
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from petasos.hermes.dashboard import router
from petasos.hermes.dashboard.scope import load_home

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    (tmp_path / "config.yaml").write_text(
        "plugins:\n  enabled: [petasos]\n  entries:\n    petasos:\n      settings: {}\n"
    )
    monkeypatch.setattr(router, "active_home", lambda: tmp_path)
    monkeypatch.setattr("petasos.hermes.home._SPOOL_PATH_OVERRIDE", None)
    app = FastAPI()
    app.include_router(router.build_router())
    return TestClient(app)


@pytest.mark.parametrize(
    "path,payload",
    [("/settings/preview", {"level": "strict"}), ("/playground", {"text": "hello"})],
)
def test_unreadable_settings_cannot_produce_a_trial_verdict(
    client: TestClient, tmp_path: Path, path: str, payload: dict[str, Any]
) -> None:
    (tmp_path / "config.yaml").write_text("- not a settings mapping\n")
    response = client.post(path, json=payload)
    assert 400 <= response.status_code < 500
    assert response.json()["error"]["code"] == "unreadable"


@pytest.mark.parametrize(
    "field,value", [("direction", 123), ("tool", 123), ("text", 123), ("arguments", [])]
)
def test_trial_rejects_invalid_input_instead_of_coercing_it(
    client: TestClient, field: str, value: Any
) -> None:
    payload = {"text": "hello", field: value}
    if field == "arguments":
        payload = {"tool": "write_file", "arguments": value}
    response = client.post("/playground", json=payload)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_input"


@pytest.mark.parametrize("bound", ["since", "until"])
def test_nan_activity_bound_is_refused(client: TestClient, bound: str) -> None:
    response = client.get("/activity", params={bound: "nan"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_query"


@pytest.mark.parametrize(
    "name", [".env", "petasos-enforcement.jsonl", "petasos-enforcement.jsonl.rot"]
)
def test_trial_protects_the_same_profile_files_as_the_gateway(
    client: TestClient, tmp_path: Path, name: str
) -> None:
    response = client.post(
        "/playground",
        json={
            "tool": "write_file",
            "arguments": {"path": str(tmp_path / name), "content": "hello"},
        },
    )
    assert response.status_code == 200
    assert response.json()["decision"] in {"approve", "block"}
    assert not (tmp_path / name).exists()


@pytest.mark.parametrize("shared_readers_guarded", [False, True])
def test_undecodable_profile_is_reported_without_internal_errors(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    shared_readers_guarded: bool,
) -> None:
    if shared_readers_guarded:
        from petasos.hermes import doctor_report
        from petasos.hermes.dashboard import scope
        from petasos.hermes.doctor_support import read_config
        from petasos.hermes.settings import profile_binding

        binding = profile_binding
        config = read_config

        def safe_binding(path: Path) -> Any:
            try:
                return binding(path)
            except UnicodeError:
                return "broken", None

        def safe_config(path: Path) -> Any:
            try:
                return config(path)
            except UnicodeError:
                return None, "broken"

        monkeypatch.setattr(scope, "profile_binding", safe_binding)
        monkeypatch.setattr(doctor_report, "read_config", safe_config)
    (tmp_path / "config.yaml").write_bytes(b"\xff\xfe")
    state = load_home(tmp_path)
    assert state.readable is False
    for path in ("/status", "/settings", "/activity"):
        response = client.get(path)
        assert response.status_code < 500
        if response.status_code >= 400:
            assert response.json()["error"]["code"] == "unreadable"
    assert client.get("/activity").status_code == 200


def test_an_unavailable_secret_route_is_unknown_not_unset(
    client: TestClient, tmp_path: Path, secret_scope: Any
) -> None:
    """Regression for PET-326: secrets Hermes could not answer for are unknown, not unset."""

    def unavailable(hermes_home: object) -> dict[str, str]:
        raise RuntimeError("route unavailable")

    secret_scope.build_profile_secret_scope = unavailable
    state = load_home(tmp_path)
    assert state.spool_key is None
    assert "through hermes" in state.verification.lower()
    assert state.secrets == {"session_secret": "unknown", "hash_key": "unknown"}
    status = client.get("/status").json()
    assert status["secrets"] == {"session_secret": "unknown", "hash_key": "unknown"}
    assert status["record_signing"]["signed"] is False
    checks = {check["id"]: check for check in status["doctor"]["checks"]}
    for key in ("session_secret", "hash_key"):
        assert checks[key]["status"] == "warn"
        assert "through Hermes" in checks[key]["summary"]
    settings = client.get("/settings").json()
    assert settings["secrets"] == {"session_secret": "unknown", "hash_key": "unknown"}


def test_a_command_in_the_tab_names_the_home_the_tab_shows(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = {"operating": {"code": "off"}, "purpose": "", "consequence": None}
    from petasos.hermes.doctor import examine
    from petasos.hermes.invocation import command

    def report(home: Path, **_options: Any) -> Any:
        add = command("scanner add presidio")
        row = {"id": "presidio", "label": "Presidio", "state": "unavailable", "fix": add}
        found = examine(home, home_reason="test", probe_plugin=False)
        return replace(found, detail={**found.detail, "scanners": [{**ready, **row}]})

    monkeypatch.setattr("petasos.hermes.dashboard.status.examine", report)
    answer = client.get("/status").json()
    named = [
        text
        for text in _strings(answer)
        if re.search(r"(hermes )?petasos (doctor|scanner|config|install)", text)
    ]
    assert any("scanner add presidio" in text for text in named), answer
    assert [text for text in named if str(tmp_path) not in text] == []


def _strings(value: object) -> list[str]:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return [value] if isinstance(value, str) else []


@pytest.mark.parametrize("after_write", [False, True])
async def test_status_assembly_does_not_block_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, after_write: bool
) -> None:
    entered = threading.Event()
    release = threading.Event()

    def slow(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        entered.set()
        release.wait(2)
        return {"protection": "off"}

    monkeypatch.setattr(router, "active_home", lambda: tmp_path)
    monkeypatch.setattr(router, "status", slow)
    if after_write:
        job = asyncio.create_task(router._after_write({}, tmp_path))
    else:
        job = asyncio.create_task(router._status(None))
    try:
        await asyncio.wait_for(asyncio.to_thread(entered.wait), timeout=1)
        assert not job.done()
    finally:
        release.set()
        await job


async def test_save_does_not_undo_a_pause_while_the_request_body_arrives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml

    config = tmp_path / "config.yaml"
    document: dict[str, Any] = {
        "plugins": {
            "enabled": ["petasos"],
            "entries": {"petasos": {"settings": {"enabled": True, "level": "balanced"}}},
        }
    }
    config.write_text(yaml.safe_dump(document))
    plugin = tmp_path / "plugins" / "petasos"
    plugin.mkdir(parents=True)
    (plugin / "plugin.yaml").write_text("name: petasos\n")
    monkeypatch.setattr(router, "active_home", lambda: tmp_path)

    class Request:
        async def json(self) -> dict[str, Any]:
            document["plugins"]["entries"]["petasos"]["settings"]["enabled"] = False
            config.write_text(yaml.safe_dump(document))
            await asyncio.sleep(0)
            return {"level": "strict"}

    def persist(values: Any, _plugin: Path) -> None:
        document["plugins"]["entries"]["petasos"]["settings"].update(values)
        config.write_text(yaml.safe_dump(document))

    monkeypatch.setattr(router, "_writer", persist)
    result = await router._save(Request())
    assert result["saved"] is True
    assert load_home(tmp_path).stored["enabled"] is False
