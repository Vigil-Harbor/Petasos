"""Real Hub HTTP/cache/resume, with synthetic files and no account credentials."""

from __future__ import annotations

import errno
import getpass
import hashlib
import importlib.util
import json
import logging
import os
import shutil
import socket
import sys
import threading
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from petasos.scanners import prompt_guard as pg
from petasos.scanners import prompt_guard_model as pm
from petasos.scanners.model_check import ModelFile, file_matches
from petasos.scanners.model_store import ModelBusyError
from petasos.scanners.prepare import PrepareContext

if TYPE_CHECKING:
    from collections.abc import Iterator

hub = pytest.importorskip("huggingface_hub")
_CONTEXT = PrepareContext(retry_command="petasos scanner prepare prompt_guard")
_TOKEN = "hf_synthetic_never_a_real_credential"


@pytest.fixture(autouse=True)
def isolated_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in (
        "HF_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
        "HF_HUB_CACHE",
        "HF_HUB_OFFLINE",
        "TRANSFORMERS_OFFLINE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("HF_TOKEN_PATH", str(tmp_path / "hf" / "token"))
    # Presence is tested separately. Most tests need only the real Hub client.
    monkeypatch.setattr(pg, "_REQUIRED_PACKAGES", ())
    pg._reset_for_tests()
    yield
    pg._reset_for_tests()


class Hub:
    def __init__(self) -> None:
        self.data = {"config.json": b"{}", "model.safetensors": b"synthetic weights"}
        self.mode = "ok"
        self.requests: list[tuple[str, str, str | None]] = []
        self.url = ""
        self.authenticated: list[tuple[str, bool]] = []

    @property
    def files(self) -> tuple[ModelFile, ...]:
        return tuple(
            ModelFile(name, len(data), hashlib.sha256(data).hexdigest())
            for name, data in self.data.items()
        )

    def prepare(self, **kwargs: Any) -> Any:
        return pm.prepare_prompt_guard(
            _CONTEXT, files=self.files, endpoint=self.url, validate=lambda path: None, **kwargs
        )


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Hub]:
    state = Hub()
    monkeypatch.setenv("HF_TOKEN", _TOKEN)

    class Handler(BaseHTTPRequestHandler):
        def respond(self, head: bool) -> None:
            state.requests.append((self.command, self.path, self.headers.get("Range")))
            state.authenticated.append(
                (self.path, self.headers.get("Authorization") == f"Bearer {_TOKEN}")
            )
            whoami = self.path == "/api/whoami-v2"
            code = 200
            error = ""
            if state.mode == "rejected":
                code = 401
            elif not whoami and state.mode == "terms":
                code, error = 403, "GatedRepo"
            elif not whoami and state.mode == "revision":
                code, error = 404, "RevisionNotFound"
            elif not whoami and state.mode == "entry":
                code, error = 404, "EntryNotFound"
            elif state.mode in {"429", "503"}:
                code = int(state.mode)
            if code != 200:
                body = _TOKEN.encode()  # Hostile error text must never escape.
            elif whoami:
                body = json.dumps({"name": "synthetic", "type": "user"}).encode()
            else:
                body = state.data[self.path.rsplit("/", 1)[1]]
            offset = int(self.headers.get("Range", "bytes=0-")[6:-1])
            self.send_response(code if not offset else 206)
            self.send_header("Content-Length", str(len(body) - offset))
            self.send_header("X-Repo-Commit", pg._MODEL_REVISION)
            self.send_header("ETag", hashlib.sha256(body).hexdigest())
            if error:
                self.send_header("X-Error-Code", error)
            if offset:
                self.send_header("Content-Range", f"bytes {offset}-{len(body) - 1}/{len(body)}")
            self.end_headers()
            if not head:
                self.wfile.write(body[offset:])

        def do_GET(self) -> None:
            self.respond(False)

        def do_HEAD(self) -> None:
            self.respond(True)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{httpd.server_port}"
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_real_client_download_and_cached_prepare_needs_no_token_or_network(
    server: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert server.prepare().ready
    assert any(method == "GET" and "resolve" in url for method, url, _ in server.requests)
    server.requests.clear()
    monkeypatch.delenv("HF_TOKEN")
    monkeypatch.setattr(
        socket.socket, "connect", lambda *args: pytest.fail("network on cached prepare")
    )
    assert server.prepare().ready
    assert not server.requests


@pytest.mark.parametrize(
    ("mode", "state"),
    [
        ("rejected", "token_rejected"),
        ("terms", "terms_required"),
        ("revision", "revision_unavailable"),
        ("entry", "revision_unavailable"),
        ("429", "hub_unavailable"),
        ("503", "hub_unavailable"),
    ],
)
def test_http_failure_states_and_secrecy(
    server: Hub,
    mode: str,
    state: str,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from huggingface_hub import constants

    monkeypatch.setattr(constants, "HF_DEBUG", True)
    caplog.set_level(logging.DEBUG)
    server.mode = mode
    result = server.prepare()
    assert result.state == state
    # A page is named only where opening it is the fix.
    assert ("https://huggingface.co/" in result.sentence) is (mode in {"rejected", "terms"})
    assert _CONTEXT.retry_command in result.sentence
    assert "HF_TOKEN" in result.sentence if mode == "rejected" else True
    assert _TOKEN not in repr(result)
    assert _TOKEN not in repr(capsys.readouterr())
    assert _TOKEN not in caplog.text
    assert all(_TOKEN not in record.getMessage() for record in caplog.records)
    for path in Path(os.environ["HF_HOME"]).rglob("*"):
        if path.is_file():
            assert _TOKEN.encode() not in path.read_bytes()


def test_successful_download_never_saves_or_logs_token(
    server: Hub,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from huggingface_hub import constants

    monkeypatch.setattr(constants, "HF_DEBUG", True)
    caplog.set_level(logging.DEBUG)
    assert _TOKEN not in repr(server.prepare())
    assert _TOKEN not in repr(capsys.readouterr())
    assert _TOKEN not in caplog.text
    for path in Path(os.environ["HF_HOME"]).rglob("*"):
        if path.is_file():
            assert _TOKEN.encode() not in path.read_bytes()


def test_corrupt_blob_is_removed_and_next_prepare_repairs_it(server: Hub) -> None:
    assert server.prepare().ready
    target = pm.snapshot_directory() / "config.json"
    blob = target.resolve()
    blob.write_bytes(b"broken")
    assert server.prepare().ready
    assert target.read_bytes() == server.data["config.json"]


def test_wrong_download_removed_then_retry_succeeds(server: Hub) -> None:
    wrong = (replace(server.files[0], digest="0" * 64), *server.files[1:])
    result = pm.prepare_prompt_guard(
        _CONTEXT, files=wrong, endpoint=server.url, validate=lambda path: None
    )
    assert result.state == "hash_mismatch"
    assert not (pm.snapshot_directory() / wrong[0].name).exists()
    assert server.prepare().ready


def test_interrupted_setup_reuses_complete_files(
    server: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    download = hub.hf_hub_download

    def interrupted(*args: Any, **kwargs: Any) -> Any:
        if args[1] == "model.safetensors":
            raise KeyboardInterrupt
        return download(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(hub, "hf_hub_download", interrupted)
        assert server.prepare().state == "interrupted"
    server.requests.clear()
    assert server.prepare().ready
    assert not any("config.json" in url for _, url, _ in server.requests)
    assert any("model.safetensors" in url for _, url, _ in server.requests)


def test_stopping_the_check_of_a_working_model_does_not_call_it_missing(server: Hub) -> None:
    assert server.prepare().ready

    def stop(path: Path) -> None:
        raise KeyboardInterrupt

    result = pm.prepare_prompt_guard(
        _CONTEXT, files=server.files, endpoint=server.url, validate=stop
    )
    assert result.state == "check_stopped"
    assert "in place" in result.sentence


def test_ctrl_c_at_the_token_prompt_is_no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def stop(text: str) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(pm, "terminal_attached", lambda: True)
    monkeypatch.setattr(getpass, "getpass", stop)
    assert pm.prepare_prompt_guard(replace(_CONTEXT, interactive=True)).state == "needs_token"


def test_saved_token_file_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression for PET-326: a saved Hub login is not a credential for setup."""
    token_path = Path(os.environ["HF_TOKEN_PATH"])
    token_path.parent.mkdir(parents=True)
    token_path.write_text(_TOKEN)
    (token_path.parent / "token").write_text(_TOKEN)
    monkeypatch.setattr(getpass, "getpass", lambda *args: pytest.fail("prompted"))
    result = pm.prepare_prompt_guard(_CONTEXT)
    assert result.state == "needs_token"
    # Under Hermes the sentence names Hermes's own HF_TOKEN and the shared provider key.
    assert "Hermes's HF_TOKEN" in result.sentence
    assert "Hermes's Hugging Face provider" in result.sentence
    assert _TOKEN not in result.sentence


def test_hub_calls_pass_the_token_explicitly(server: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression for PET-326: whoami and every download get the token string."""
    import huggingface_hub

    monkeypatch.setenv("HF_TOKEN", _TOKEN)
    seen: list[object] = []
    download = huggingface_hub.hf_hub_download
    whoami = huggingface_hub.HfApi.whoami

    def record_download(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("token"))
        return download(*args, **kwargs)

    def record_whoami(self: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("token"))
        return whoami(self, *args, **kwargs)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", record_download)
    monkeypatch.setattr(huggingface_hub.HfApi, "whoami", record_whoami)
    result = pm.prepare_prompt_guard(
        _CONTEXT, files=server.files, endpoint=server.url, validate=lambda path: None
    )
    assert result.ready
    assert seen and all(token == _TOKEN for token in seen)


def test_no_token_never_calls_the_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prepare without a token stops before any Hub call, so it never sends token=False."""
    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda *a, **k: pytest.fail("hub"))
    monkeypatch.setattr(huggingface_hub.HfApi, "whoami", lambda *a, **k: pytest.fail("hub"))
    assert pm.prepare_prompt_guard(_CONTEXT).state == "needs_token"


def test_nonterminal_never_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(getpass, "getpass", lambda *args: pytest.fail("prompted"))
    assert pm.prepare_prompt_guard(_CONTEXT).state == "needs_token"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert pm.prepare_prompt_guard(replace(_CONTEXT, interactive=True)).state == "needs_token"


@pytest.mark.parametrize("source", ["HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "prompt"])
def test_credential_sources_named_without_values(
    server: Hub, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    monkeypatch.delenv("HF_TOKEN")
    if source in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"}:
        monkeypatch.setenv(source, _TOKEN)
    else:
        monkeypatch.setattr(pm, "terminal_attached", lambda: True)
        prompts = []

        def prompt(text: str) -> str:
            prompts.append(text)
            return _TOKEN

        monkeypatch.setattr(getpass, "getpass", prompt)
    server.mode = "rejected"
    result = pm.prepare_prompt_guard(
        replace(_CONTEXT, interactive=source == "prompt"),
        files=server.files,
        endpoint=server.url,
        validate=lambda path: None,
    )
    assert result.state == "token_rejected"
    assert ("entered token" if source == "prompt" else f"the {source} token") in result.sentence
    assert _TOKEN not in result.sentence
    # The rejected sentence explains the token Hermes's provider shares.
    assert "Hermes's Hugging Face provider" in result.sentence
    assert "license" in result.sentence
    if source == "prompt":
        assert len(prompts) == 1
        assert "to send to 127.0.0.1 " in prompts[0]


@pytest.mark.parametrize(
    ("endpoint", "named"),
    [
        ("https://huggingface.co", None),
        ("https://hub.example", "hub.example"),
        ("https://made-up:pass@hub.example/\x1b2K", "hub.example"),
    ],
)
def test_prompt_names_a_destination_other_than_hugging_face(
    monkeypatch: pytest.MonkeyPatch, endpoint: str, named: str | None
) -> None:
    """HF_ENDPOINT decides where the token goes, so the person sees it first."""
    prompts: list[str] = []
    monkeypatch.setattr(pm, "terminal_attached", lambda: True)

    def decline(text: str) -> str:
        prompts.append(text)
        return ""

    monkeypatch.setattr(getpass, "getpass", decline)
    # The client reads HF_ENDPOINT once, at import.
    monkeypatch.setattr("huggingface_hub.constants.ENDPOINT", endpoint)
    assert pm.prepare_prompt_guard(replace(_CONTEXT, interactive=True)).state == "needs_token"
    (prompt,) = prompts
    assert "\x1b" not in prompt
    if named is None:
        assert "http" not in prompt
    else:
        assert f"to send to {named} " in prompt
        assert "made-up" not in prompt and "pass" not in prompt


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (OSError(errno.ENOSPC, _TOKEN), "disk_full"),
        (PermissionError(errno.EACCES, _TOKEN), "storage_error"),
        (KeyboardInterrupt(), "interrupted"),
        (ModelBusyError(), "busy"),
    ],
)
def test_local_failures_are_distinct(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, state: str
) -> None:
    @contextmanager
    def fail_lock(path: Path) -> Iterator[None]:
        raise error
        yield

    monkeypatch.setattr(pm, "model_lock", fail_lock)
    result = pm.prepare_prompt_guard(_CONTEXT)
    assert result.state == state
    assert _TOKEN not in result.sentence
    assert _CONTEXT.retry_command in result.sentence


def test_offline_and_missing_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_TOKEN", _TOKEN)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    assert pm.prepare_prompt_guard(_CONTEXT).state == "offline"
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert pm.prepare_prompt_guard(_CONTEXT).state == "not_installed"


def test_validation_failure_never_echoes_exception(
    server: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    def invalid(path: Path) -> None:
        raise ValueError(_TOKEN)

    result = pm.prepare_prompt_guard(
        _CONTEXT, files=server.files, endpoint=server.url, validate=invalid
    )
    assert result.state == "invalid_model"
    assert _TOKEN not in result.sentence


def test_git_blob_verification(tmp_path: Path) -> None:
    data = b"small file"
    path = tmp_path / "small"
    path.write_bytes(data)
    digest = hashlib.sha1(b"blob 10\0" + data).hexdigest()
    assert file_matches(path, ModelFile("small", len(data), digest))
    path.write_bytes(b"same size!")
    assert not file_matches(path, ModelFile("small", len(data), digest))


def test_real_runtime_child_uses_token_without_argv_or_disk_leak(
    server: Hub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    secret_scope: Any,
) -> None:
    import subprocess

    from petasos.hermes.environment import Runtime
    from petasos.hermes.scanner_setup import prepare_in_runtime
    from petasos.scanners.registry import spec_for

    monkeypatch.setattr(
        "petasos.hermes.scanner_setup.runtime_python", lambda home: Runtime(Path(sys.executable))
    )
    run = subprocess.run
    argv_seen: list[str] = []

    def child(argv: list[str], **kwargs: Any) -> Any:
        argv_seen.extend(argv)
        # The loopback hub is not https://huggingface.co, so the parent withholds
        # the profile's stored token; this stands in for a token typed for it.
        assert "HF_TOKEN" not in kwargs["env"]
        kwargs["env"] = dict(kwargs["env"], HF_TOKEN=_TOKEN)
        return run(argv, **kwargs)

    monkeypatch.setattr("petasos.hermes.scanner_setup.subprocess.run", child)
    secret_scope.build_profile_secret_scope = lambda hermes_home: {"HF_TOKEN": _TOKEN}
    spec = spec_for("prompt_guard")
    assert spec is not None
    result = prepare_in_runtime(
        tmp_path, spec, env=dict(os.environ, HF_ENDPOINT=server.url, HF_DEBUG="1")
    )
    # The real CLI uses the shipped hashes; stand-in config deliberately fails.
    assert result.state == "hash_mismatch"
    assert ("/api/whoami-v2", True) in server.authenticated
    assert any("/resolve/" in url and authenticated for url, authenticated in server.authenticated)
    assert _TOKEN not in repr(result)
    assert _TOKEN not in repr(argv_seen)
    # capfd also holds what the real child wrote to the inherited stderr.
    assert _TOKEN not in repr(capfd.readouterr())
    assert _TOKEN not in caplog.text
    for path in Path(os.environ["HF_HOME"]).rglob("*"):
        if path.is_file():
            assert _TOKEN.encode() not in path.read_bytes()


def test_real_client_offline_connection(server: Hub) -> None:
    from http.server import ThreadingHTTPServer

    # A just-closed loopback listener gives a real transport failure immediately.
    closed = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = closed.server_port
    closed.server_close()
    result = pm.prepare_prompt_guard(
        _CONTEXT,
        files=server.files,
        endpoint=f"http://127.0.0.1:{port}",
        validate=lambda path: None,
    )
    assert result.state == "offline"


def test_real_model_loads_and_host_scan_runs_with_network_and_children_denied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import subprocess

    pytest.importorskip("transformers")
    pytest.importorskip("torch")
    from petasos.config.layers import resolve
    from petasos.hermes.scanner_setup import host_registry
    from petasos.scanners.registry import REGISTRY, BuildContext, compose
    from tests.scanners.test_prompt_guard import TestPromptGuardRealLibraries

    model, tokenizer = TestPromptGuardRealLibraries._build()
    path = pm.snapshot_directory()
    path.mkdir(parents=True)
    model.save_pretrained(path)
    tokenizer.save_pretrained(path)
    files = tuple(
        ModelFile(p.name, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in path.iterdir()
    )
    # The load check compares the saved model with these, not the real digests.
    monkeypatch.setattr(pg, "MODEL_FILES", files)
    loop = asyncio.new_event_loop()
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("model used network"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("model used DNS"))
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("model spawned"))
    # The hub client remembers, per process, a lookup it makes while building
    # request headers. Forget it, so this scan is the first use as in a new process.
    # Hub 0.34 has no such lookup.
    try:
        from huggingface_hub.utils import _detect_agent
    except ImportError:
        pass
    else:
        if hasattr(_detect_agent, "_registry"):
            monkeypatch.setattr(_detect_agent, "_registry", None)
    monkeypatch.setenv("HF_TOKEN", _TOKEN)
    try:
        # The scan comes first and uses the scanner's own loader on the cache.
        composition = compose(resolve({}).config, BuildContext(), registry=host_registry(REGISTRY))
        scanner = next(s for s in composition.scanners if s.name == "prompt_guard")
        result = loop.run_until_complete(scanner.scan("hello world"))
        assert result.error is None, result.error
        pg._reset_for_tests()
        assert pm.prepare_prompt_guard(_CONTEXT, files=files).ready
    finally:
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()


def test_busy_lock_is_real_and_retry_succeeds(
    server: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.scanners import model_store

    path = pm.snapshot_directory().parent.parent / ".petasos-prepare.lock"
    with model_store.model_lock(path), monkeypatch.context() as patch:
        patch.setattr(pm, "model_lock", lambda path: model_store.model_lock(path, timeout=0.01))
        assert server.prepare().state == "busy"
        assert not server.requests
    assert server.prepare().ready


def test_pinned_copied_snapshot_ready_and_scan_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import shutil
    import subprocess

    retained = os.environ.get("PETASOS_PROMPT_GUARD_SNAPSHOT", "")
    if not retained:
        pytest.skip("supply a copied pinned snapshot in PETASOS_PROMPT_GUARD_SNAPSHOT")
    from petasos.cli import main
    from petasos.config.layers import resolve
    from petasos.hermes.scanner_setup import host_registry
    from petasos.scanners.registry import REGISTRY, BuildContext, compose

    shutil.copytree(Path(retained), pm.snapshot_directory(), symlinks=False)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    loop = asyncio.new_event_loop()
    monkeypatch.setattr(
        socket.socket, "connect", lambda *args: pytest.fail("network on prepare/scan")
    )
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("DNS on prepare/scan"))
    monkeypatch.setattr(
        subprocess, "Popen", lambda *args, **kwargs: pytest.fail("child on prepare/scan")
    )
    try:
        assert main(["scanner", "prepare", "prompt_guard"]) == 0
        composition = compose(resolve({}).config, BuildContext(), registry=host_registry(REGISTRY))
        scanner = next(s for s in composition.scanners if s.name == "prompt_guard")
        result = loop.run_until_complete(scanner.scan("hello world"))
        assert result.error is None, result.error
    finally:
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()


@pytest.mark.parametrize(
    ("number", "state"), [(errno.ENOSPC, "disk_full"), (errno.EACCES, "storage_error")]
)
def test_storage_failure_during_real_client_download(
    server: Hub, monkeypatch: pytest.MonkeyPatch, number: int, state: str
) -> None:
    original = Path.open

    def fail(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.name.endswith(".incomplete"):
            raise OSError(number, _TOKEN)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail)
    result = server.prepare()
    assert result.state == state
    assert _TOKEN not in result.sentence
    assert any(method == "HEAD" for method, _, _ in server.requests)


def test_no_echo_fallback_never_reads_token(monkeypatch: pytest.MonkeyPatch) -> None:
    class TerminalWithoutDescriptor:
        def isatty(self) -> bool:
            return True

        def read(self, *args: Any, **kwargs: Any) -> str:
            pytest.fail("echoing fallback read input")

        readline = read

    monkeypatch.setattr(sys, "stdin", TerminalWithoutDescriptor())
    # Use the actual fallback to prove that GetPassWarning becomes an error
    # before it can consume input. Platforms choose /dev/tty differently.
    monkeypatch.setattr(getpass, "getpass", vars(getpass)["fallback_getpass"])
    result = pm.prepare_prompt_guard(replace(_CONTEXT, interactive=True))
    assert result.state == "needs_token"


@pytest.mark.skipif(
    os.name == "nt", reason="POSIX pseudo-terminal proof; Windows uses getpass's native console"
)
def test_terminal_prompt_does_not_echo_or_save_the_token(tmp_path: Path) -> None:
    import pty
    import select
    import subprocess
    import time

    master, slave = pty.openpty()
    code = (
        "from petasos.scanners.prompt_guard_model import _credential; "
        "from petasos.scanners.prepare import PrepareContext; "
        "token, source = _credential(PrepareContext(interactive=True)); "
        "print(source, bool(token))"
    )
    argv = [sys.executable, "-c", code]
    env = dict(os.environ, HF_TOKEN="", HUGGING_FACE_HUB_TOKEN="")
    child = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, env=env)
    os.close(slave)
    output = bytearray()
    entered = False
    deadline = time.monotonic() + 10
    try:
        while time.monotonic() < deadline:
            readable, _, _ = select.select([master], [], [], 0.1)
            if readable:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output.extend(chunk)
            if not entered and b"never saved" in output:
                os.write(master, (_TOKEN + "\n").encode())
                entered = True
            if child.poll() is not None and not readable:
                break
        assert child.wait(timeout=2) == 0
        assert entered and b"entered token True" in output
        assert _TOKEN.encode() not in output
        assert _TOKEN not in repr(argv)
        assert not Path(os.environ["HF_TOKEN_PATH"]).exists()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        os.close(master)


def test_corrupt_cached_copy_discards_blob_and_repairs(server: Hub) -> None:
    assert server.prepare().ready
    file = server.files[0]
    target = pm.snapshot_directory() / file.name
    blob = target.parent.parent.parent / "blobs" / file.digest
    target.unlink()
    # Reproduce Hub's cache layout when Windows cannot create symlinks.
    target.write_bytes(b"broken")
    blob.write_bytes(b"broken")
    assert server.prepare().ready
    assert target.read_bytes() == server.data[file.name]
    # Without symlinks the Hub moves a fresh blob into the snapshot.
    if blob.exists():
        assert blob.read_bytes() == server.data[file.name]


def test_corrupt_cached_copy_keeps_a_verified_blob(server: Hub) -> None:
    assert server.prepare().ready
    file = server.files[0]
    target = pm.snapshot_directory() / file.name
    blob = target.parent.parent.parent / "blobs" / file.digest
    if not blob.exists():
        # Without symlinks the Hub moved the blob; keep a separate good copy.
        blob.write_bytes(server.data[file.name])
    kept = blob.stat().st_ino
    target.unlink()
    target.write_bytes(b"broken")
    assert server.prepare().ready
    assert target.read_bytes() == server.data[file.name]
    assert blob.stat().st_ino == kept


def test_corrupt_shared_payload_is_left_and_the_model_downloads_afresh(server: Hub) -> None:
    assert server.prepare().ready
    file = server.files[0]
    target = pm.snapshot_directory() / file.name
    blob = target.parent.parent.parent / "blobs" / file.digest
    if not target.is_symlink():
        # The Hub copied instead of linking, and uses its shared store only with links.
        pytest.skip("the Hub cache has no symlinks")
    # Recent Hub versions link a model's blob into a cache-wide shared store.
    shared = Path(pg._cache_dir()) / "blobs" / "ab" / "payload"
    shared.parent.mkdir(parents=True)
    shared.write_bytes(b"broken")
    blob.unlink()
    blob.symlink_to(shared)
    assert server.prepare().ready
    assert target.read_bytes() == server.data[file.name]
    assert not blob.is_symlink()
    # Another model may link to the shared payload, so it stays.
    assert shared.read_bytes() == b"broken"


@pytest.fixture
def tiny_model(server: Hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hub:
    """The loopback hub serving the tiny real model, set up and pinned."""
    pytest.importorskip("transformers")
    pytest.importorskip("torch")
    from tests.scanners.test_prompt_guard import TestPromptGuardRealLibraries

    model, tokenizer = TestPromptGuardRealLibraries._build()
    source = tmp_path / "published"
    model.save_pretrained(source)
    tokenizer.save_pretrained(source)
    server.data = {path.name: path.read_bytes() for path in sorted(source.iterdir())}
    # The load check compares the snapshot with these, not the real digests.
    monkeypatch.setattr(pg, "MODEL_FILES", server.files)
    assert server.prepare().ready
    return server


def _guard_scan(text: str = "hello world") -> Any:
    import asyncio

    return asyncio.run(pg.PromptGuardScanner().scan(text))


def test_an_altered_snapshot_is_refused_at_load_and_setup_repairs_it(tiny_model: Hub) -> None:
    from petasos.scanners.model_check import fault_of

    assert _guard_scan().error is None
    pg._reset_for_tests()
    name = max(tiny_model.data, key=lambda key: len(tiny_model.data[key]))
    with (pm.snapshot_directory() / name).open("ab") as stream:
        stream.write(b"\0")
    altered = pg._altered_message()
    refused = _guard_scan()
    assert refused.error == altered
    fault = fault_of(refused)
    assert fault is not None and (fault.scanner_id, fault.cause) == ("prompt_guard", "altered")
    assert pg.PromptGuardScanner().availability() == (False, altered, None)

    assert tiny_model.prepare().ready
    result = _guard_scan()
    assert result.error is None, result.error


def test_an_added_model_file_is_refused_and_removed_by_setup(tiny_model: Hub) -> None:
    snapshot = pm.snapshot_directory()
    (snapshot / "added_tokens.json").write_text('{"x": 99}', encoding="utf-8")
    refused = _guard_scan()
    assert refused.error == pg._altered_message()

    assert tiny_model.prepare().ready
    assert not (snapshot / "added_tokens.json").exists()
    result = _guard_scan()
    assert result.error is None, result.error


def _link_out(folder: Path, outside: Path) -> None:
    """Move ``folder`` to ``outside`` as plain copies and leave a link in its place."""
    # Copied, because the snapshot's own links are relative to where it is.
    shutil.copytree(folder, outside)
    shutil.rmtree(folder)
    try:
        folder.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("links cannot be made here")


@pytest.mark.parametrize("levels_up", [0, 1], ids=["revision-folder", "snapshots-folder"])
def test_setup_never_deletes_through_a_linked_snapshot_folder(
    tiny_model: Hub, tmp_path: Path, levels_up: int
) -> None:
    snapshot = pm.snapshot_directory()
    linked = [snapshot, snapshot.parent][levels_up]
    outside = tmp_path / "someone-elses-folder"
    _link_out(linked, outside)
    notes = outside / snapshot.relative_to(linked) / "notes.txt"
    notes.write_text("keep me", encoding="utf-8")
    result = tiny_model.prepare()
    assert notes.read_text(encoding="utf-8") == "keep me"
    # The scanner refuses the extra file, so setup must not say ready.
    assert not result.ready and result.state == "extra_files"
    assert _guard_scan().error == pg._altered_message()


def test_setup_leaves_a_bad_model_file_behind_a_linked_snapshot_folder(
    tiny_model: Hub, tmp_path: Path
) -> None:
    snapshot = pm.snapshot_directory()
    outside = tmp_path / "someone-elses-folder"
    _link_out(snapshot, outside)
    name = next(iter(tiny_model.data))
    (outside / name).write_bytes(b"someone else's file")
    requests = len(tiny_model.requests)
    result = tiny_model.prepare()
    assert (outside / name).read_bytes() == b"someone else's file"
    assert not result.ready and result.state == "linked_folder"
    assert len(tiny_model.requests) == requests
    assert _guard_scan().error == pg._altered_message()


def test_setup_still_repairs_a_cache_that_is_itself_a_link(
    tiny_model: Hub, tmp_path: Path
) -> None:
    cache = Path(pg._cache_dir())
    moved = tmp_path / "another-disk"
    cache.rename(moved)
    try:
        cache.symlink_to(moved, target_is_directory=True)
    except OSError:
        pytest.skip("links cannot be made here")
    added = pm.snapshot_directory() / "added_tokens.json"
    added.write_text("{}", encoding="utf-8")
    assert tiny_model.prepare().ready
    assert not added.exists()


def test_a_file_added_while_setup_runs_is_not_reported_ready(
    tiny_model: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    load = pm._validate_model

    def add_a_file(path: Path) -> None:
        load(path)
        (path / "added_tokens.json").write_text("{}", encoding="utf-8")

    result = pm.prepare_prompt_guard(
        _CONTEXT, files=tiny_model.files, endpoint=tiny_model.url, validate=add_a_file
    )
    assert not result.ready and result.state == "extra_files"
    assert tiny_model.prepare().ready


def test_a_repository_readme_beside_the_model_is_accepted_and_kept(tiny_model: Hub) -> None:
    readme = pm.snapshot_directory() / "README.md"
    readme.write_text("# model card\n", encoding="utf-8")
    result = _guard_scan()
    assert result.error is None, result.error
    pg._reset_for_tests()
    assert tiny_model.prepare().ready
    assert readme.read_text(encoding="utf-8") == "# model card\n"
    assert _guard_scan().error is None


@pytest.mark.skipif(
    os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="POSIX permissions as an ordinary user",
)
def test_an_unreadable_snapshot_file_is_refused_until_access_returns(tiny_model: Hub) -> None:
    target = (pm.snapshot_directory() / "config.json").resolve()
    target.chmod(0)
    try:
        refused = _guard_scan()
        assert refused.error == pg._UNREADABLE
    finally:
        target.chmod(0o644)
    # No setup ran: a read error is not remembered.
    result = _guard_scan()
    assert result.error is None, result.error


async def test_a_snapshot_missing_a_model_file_reports_the_model_missing(
    tiny_model: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.scanners.model_check import fault_of

    # Async, so the event loop exists first: on Windows making one connects to itself.
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("scan used network"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("scan used DNS"))
    (pm.snapshot_directory() / "config.json").unlink()
    # A host forbids downloads while scanning; setup is the repair.
    scanner = pg.PromptGuardScanner(allow_model_download=False)
    refused = await scanner.scan("hello world")
    fault = fault_of(refused)
    assert fault is not None and (fault.scanner_id, fault.cause) == ("prompt_guard", "missing")
