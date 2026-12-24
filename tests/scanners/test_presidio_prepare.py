"""Real download/resume/extraction against a small loopback HTTP archive."""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import shutil
import socket
import ssl
import stat
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal

import pytest

from petasos.scanners import model_store, presidio_model
from petasos.scanners.model_check import archive_tree_digest
from petasos.scanners.model_store import model_directory
from petasos.scanners.prepare import PrepareContext, PrepareResult
from petasos.scanners.presidio_model import ModelRelease, prepare_presidio

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_CONTEXT = PrepareContext(retry_command="petasos scanner prepare presidio")
# The test server is on loopback; a proxy in the environment must not get the request.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


_POSIX_USER = os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0


def _archive(entries: dict[str, bytes]) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as wheel:
        for name, data in entries.items():
            wheel.writestr(name, data)
    return stream.getvalue()


_PREFIX = "en_core_web_lg/en_core_web_lg-3.8.0/"


def _model_archive(**extra: bytes) -> bytes:
    return _archive({_PREFIX + "config.cfg": b"data", _PREFIX + "meta.json": b"{}", **extra})


class Server:
    def __init__(self) -> None:
        self.data = _model_archive()
        self.ranges: list[str | None] = []
        self.cut = False
        self.url = ""

    def open(self, request: urllib.request.Request) -> Any:
        request.full_url = self.url
        return _DIRECT.open(request, timeout=2)


@pytest.fixture
def server() -> Iterator[Server]:
    state = Server()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requested = self.headers.get("Range")
            state.ranges.append(requested)
            start = int(requested.removeprefix("bytes=").removesuffix("-")) if requested else 0
            self.send_response(206 if start else 200)
            remaining = state.data[start:]
            self.send_header("Content-Length", str(len(remaining)))
            if start:
                self.send_header(
                    "Content-Range", f"bytes {start}-{len(state.data) - 1}/{len(state.data)}"
                )
            self.end_headers()
            if state.cut:
                self.wfile.write(remaining[:100])
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_RDWR)
            else:
                self.wfile.write(remaining)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{httpd.server_port}/model.whl"
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


@pytest.fixture
def model_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(presidio_model, "installed_spacy", lambda: "3.8.18")
    return tmp_path / "models"


def _release(server: Server) -> ModelRelease:
    return replace(
        presidio_model.RELEASES[-1],
        sha256=hashlib.sha256(server.data).hexdigest(),
        files_sha256=archive_tree_digest(io.BytesIO(server.data), _PREFIX),
    )


def _loads(path: Path) -> None:
    return None


def _prepare(
    server: Server,
    release: ModelRelease | None = None,
    *,
    validate: Callable[[Path], None] = _loads,
) -> PrepareResult:
    return prepare_presidio(
        _CONTEXT,
        releases=(_release(server) if release is None else release,),
        open_url=server.open,
        validate=validate,
    )


def test_clean_fetch_and_second_run_contacts_nothing(server: Server, model_root: Path) -> None:
    assert _prepare(server).ready
    assert _prepare(server).ready
    assert server.ranges == [None]
    assert list(model_root.rglob(".petasos-verified"))
    assert not list(model_root.rglob("*.py"))


def test_a_damaged_model_is_reported_before_anything_loads_it(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from petasos.scanners import presidio

    release = _release(server)
    scanner = presidio.PresidioScanner(allow_model_download=False)
    presidio._reset_for_tests()
    try:
        folder = presidio_model._destination(release)
        monkeypatch.setattr(presidio_model, "model_folder", lambda: (folder, release))
        assert scanner.check_model() is None

        assert _prepare(server, release).ready
        assert scanner.check_model() is None
        # Asked again about the same files, it opens none: a stalled disk that
        # still answers for sizes and times cannot hold up the report.
        with monkeypatch.context() as stalled:
            stalled.setattr(io, "open", lambda *_a, **_k: pytest.fail("opened a file"))
            assert scanner.check_model() is None

        if _POSIX_USER:
            (folder / "config.cfg").chmod(0)
            assert scanner.check_model() == presidio_model.MODEL_UNREADABLE
            (folder / "config.cfg").chmod(0o600)
            assert scanner.check_model() is None

        # The same size, so only the contents tell.
        (folder / "config.cfg").write_bytes(b"DATA")
        os.utime(folder / "config.cfg", ns=(1, 1))
        assert scanner.check_model() == presidio_model.MODEL_ALTERED

        # Asked again about the same files, it does not read them again.
        monkeypatch.setattr(presidio_model, "model_matches", lambda *_: pytest.fail("read again"))
        assert scanner.check_model() == presidio_model.MODEL_ALTERED
        monkeypatch.undo()
    finally:
        presidio._reset_for_tests()


@pytest.mark.skipif(not _POSIX_USER, reason="POSIX permissions as an ordinary user")
@pytest.mark.parametrize("closed", ["marker", "folder", "parent"])
def test_a_model_this_account_may_not_look_at_is_not_called_missing(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch, closed: str
) -> None:
    release = _release(server)
    folder = presidio_model._destination(release)
    monkeypatch.setattr(presidio_model, "model_folder", lambda: (folder, release))
    assert presidio_model.absent_reason() == presidio_model.MODEL_MISSING
    assert _prepare(server, release).ready
    target = {"marker": folder / ".petasos-verified", "folder": folder, "parent": folder.parent}
    mode = target[closed].stat().st_mode
    target[closed].chmod(0)
    try:
        assert presidio_model.prepared_model() is None
        assert presidio_model.absent_reason() == presidio_model.MODEL_UNREADABLE
    finally:
        target[closed].chmod(mode)
    assert presidio_model.prepared_model() == folder


def test_a_repair_that_cannot_download_keeps_the_copy_it_would_replace(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _prepare(server).ready
    folder = presidio_model._destination(_release(server))
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    # Stands in for a file this account may not read: undamaged, and refused.
    with monkeypatch.context() as denied:
        denied.setattr(presidio_model, "_intact", lambda *_: False)
        with monkeypatch.context() as down:
            down.setattr(server, "open", _refuse)
            assert _prepare(server).state == "offline"
        assert {p.name: p.read_bytes() for p in folder.iterdir()} == before

        # A new copy that cannot take the old one's place leaves it there too.
        original = os.replace

        def stuck(source: Path, destination: Path) -> None:
            if "-staging-" in source.name:
                raise PermissionError(13, "in use", str(destination))
            original(source, destination)

        with monkeypatch.context() as busy:
            busy.setattr("petasos.scanners.model_store.os.replace", stuck)
            assert _prepare(server).state == "storage_error"
        assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
        (folder / "old").touch()
        assert _prepare(server).ready
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    assert [p.name for p in folder.parent.iterdir() if p.is_dir()] == [folder.name]


def _refuse(_request: urllib.request.Request) -> Any:
    raise urllib.error.URLError("no network")


def test_a_download_is_announced_before_it_starts_and_a_ready_model_is_quiet(
    server: Server, model_root: Path
) -> None:
    said: list[tuple[str, int]] = []

    def note(sentence: str) -> None:
        said.append((sentence, len(server.ranges)))

    context = replace(_CONTEXT, notify=note)

    def run() -> PrepareResult:
        return prepare_presidio(
            context, releases=(_release(server),), open_url=server.open, validate=lambda path: None
        )

    assert run().ready
    assert len(said) == 1
    sentence, requests_before = said[0]
    assert "\n" not in sentence
    assert requests_before == 0
    assert run().ready
    assert len(said) == 1


def test_cut_connection_resumes(server: Server, model_root: Path) -> None:
    server.cut = True
    result = _prepare(server)
    assert result.state == "offline"
    assert not list(model_root.rglob(".petasos-verified"))
    server.cut = False
    assert _prepare(server).ready
    assert server.ranges == [None, "bytes=100-"]


def test_hash_mismatch_leaves_nothing_loadable(server: Server, model_root: Path) -> None:
    result = _prepare(server, replace(_release(server), sha256="0" * 64))
    assert result.state == "hash_mismatch"
    assert not list(model_root.rglob(".petasos-verified"))
    assert not list(model_root.rglob("*.partial"))
    assert not list(model_root.rglob("config.cfg"))


# zipfile on Windows turns a backslash into a slash, so the backslash case also
# climbs out: one rule or the other refuses it on every platform.
@pytest.mark.parametrize("name", ["../escape", "/escape", "C:/escape", "..\\escape"])
def test_hostile_paths_are_refused(server: Server, model_root: Path, name: str) -> None:
    server.data = _model_archive(**{name: b"hostile"})
    assert _prepare(server).state == "unsafe_archive"
    assert not list(model_root.rglob(".petasos-verified"))
    assert not (model_root.parent / "escape").exists()


def test_a_link_entry_is_refused(server: Server, model_root: Path) -> None:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as wheel:
        wheel.writestr(_PREFIX + "config.cfg", b"data")
        wheel.writestr(_PREFIX + "meta.json", b"{}")
        link = zipfile.ZipInfo(_PREFIX + "link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        wheel.writestr(link, "/etc/hosts")
    server.data = stream.getvalue()
    assert _prepare(server).state == "unsafe_archive"
    assert not list(model_root.rglob(".petasos-verified"))


def test_names_that_differ_only_by_case_are_refused(server: Server, model_root: Path) -> None:
    server.data = _model_archive(**{_PREFIX + "CONFIG.cfg": b"other"})
    assert _prepare(server).state == "unsafe_archive"
    assert not list(model_root.rglob(".petasos-verified"))


@pytest.mark.parametrize("extra", [-40, 0, 500])
def test_a_partial_that_is_not_this_model_does_not_block_setup_for_good(
    server: Server, model_root: Path, extra: int
) -> None:
    """Shorter than the model, exactly as long, or longer: the next runs recover."""
    path = presidio_model._destination(_release(server))
    path.parent.mkdir(parents=True)
    path.with_name(path.name + ".partial").write_bytes(b"z" * (len(server.data) + extra))
    first = _prepare(server)
    assert not first.ready
    assert not list(model_root.rglob("config.cfg"))
    assert _prepare(server).ready


def test_a_published_model_that_lost_a_file_is_fetched_again(
    server: Server, model_root: Path
) -> None:
    assert _prepare(server).ready
    path = presidio_model._destination(_release(server))
    (path / "config.cfg").unlink()
    assert _prepare(server).ready
    assert (path / "config.cfg").read_bytes() == b"data"
    assert server.ranges == [None, None]


def test_a_published_model_that_no_longer_loads_is_fetched_again(
    server: Server, model_root: Path
) -> None:
    assert _prepare(server).ready
    path = presidio_model._destination(_release(server))
    (path / "meta.json").write_bytes(b"{")

    def parses(directory: Path) -> None:
        json.loads((directory / "meta.json").read_bytes())

    assert _prepare(server, validate=parses).ready
    assert (path / "meta.json").read_bytes() == b"{}"
    assert server.ranges == [None, None]


def test_every_release_ships_a_files_digest() -> None:
    for release in presidio_model.RELEASES:
        assert len(release.files_sha256) == 64
        assert all(char in "0123456789abcdef" for char in release.files_sha256)


def test_a_published_model_whose_file_changed_but_still_loads_is_fetched_again(
    server: Server, model_root: Path
) -> None:
    assert _prepare(server).ready
    path = presidio_model._destination(_release(server))
    (path / "config.cfg").write_bytes(b"altered but loads")
    loaded: list[Path] = []
    assert _prepare(server, validate=loaded.append).ready
    assert (path / "config.cfg").read_bytes() == b"data"
    assert server.ranges == [None, None]
    # The altered folder was never handed to the loader; the fresh copy was.
    assert all(folder != path for folder in loaded)


@pytest.mark.skipif(
    os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="POSIX permissions as an ordinary user",
)
def test_a_published_model_with_an_unreadable_file_is_fetched_again(
    server: Server, model_root: Path
) -> None:
    assert _prepare(server).ready
    path = presidio_model._destination(_release(server))
    (path / "config.cfg").chmod(0)
    result = _prepare(server)
    assert result.ready, result.sentence
    assert (path / "config.cfg").read_bytes() == b"data"


def test_an_added_file_in_a_published_model_is_fetched_again(
    server: Server, model_root: Path
) -> None:
    assert _prepare(server).ready
    path = presidio_model._destination(_release(server))
    (path / "added_tokens.json").write_bytes(b"{}")
    assert _prepare(server).ready
    assert not (path / "added_tokens.json").exists()
    assert server.ranges == [None, None]


def test_a_release_whose_files_digest_does_not_match_publishes_nothing(
    server: Server, model_root: Path
) -> None:
    release = replace(_release(server), files_sha256="0" * 64)
    result = _prepare(server, release)
    assert result.state == "invalid_model"
    assert not presidio_model._destination(release).exists()
    assert not list(model_root.rglob(".petasos-verified"))


def test_an_archive_left_beside_a_published_model_is_removed(
    server: Server, model_root: Path
) -> None:
    assert _prepare(server).ready
    path = presidio_model._destination(_release(server))
    archive = path.with_name(path.name + ".whl")
    archive.write_bytes(server.data)
    assert _prepare(server).ready
    assert not archive.exists()
    assert server.ranges == [None]


def test_a_cached_archive_over_the_size_limit_is_dropped_without_being_read(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = presidio_model._destination(_release(server))
    path.parent.mkdir(parents=True)
    archive = path.with_name(path.name + ".whl")
    archive.write_bytes(server.data)
    release = _release(server)
    monkeypatch.setattr(model_store, "MAX_DOWNLOAD_BYTES", len(server.data) - 1)

    def read(_path: Path) -> str:
        raise AssertionError("an oversize file was hashed")

    monkeypatch.setattr(model_store, "sha256", read)
    assert _prepare(server, release).state == "unsafe_archive"
    assert not archive.exists()


def test_a_download_sent_away_from_https_has_its_own_state(
    server: Server, model_root: Path
) -> None:
    def production(request: urllib.request.Request) -> Any:
        request.full_url = server.url
        return model_store.open_https(request)

    result = prepare_presidio(
        _CONTEXT, releases=(_release(server),), open_url=production, validate=_loads
    )
    assert result.state == "insecure_download"
    assert server.ranges == []


@pytest.mark.skipif(os.name == "nt", reason="creating a link needs a privilege")
def test_a_model_directory_that_cannot_be_resolved_is_a_storage_problem(
    server: Server, model_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    monkeypatch.setenv("PETASOS_MODEL_DIR", str(tmp_path / "a" / "models"))
    assert presidio_model.prepared_model() is None
    assert _prepare(server).state == "storage_error"
    assert server.ranges == []


def test_build_context_keeps_its_positional_order() -> None:
    from petasos.scanners.registry import BuildContext

    owner, key = object(), object()
    context = BuildContext(owner, key)
    assert context.semgrep_lifecycle is owner
    assert context.semgrep_scheduling_key is key
    assert context.allow_model_download is True


def test_a_link_where_the_model_belongs_is_not_followed(
    server: Server, model_root: Path, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("kept", encoding="utf-8")
    path = presidio_model._destination(_release(server))
    path.parent.mkdir(parents=True)
    if sys.platform == "win32":
        import _winapi

        # A junction needs no privilege; a symbolic link does.
        _winapi.CreateJunction(str(elsewhere), str(path))
    else:
        path.symlink_to(elsewhere, target_is_directory=True)
    assert not _prepare(server).ready
    assert sorted(item.name for item in elsewhere.iterdir()) == ["keep"]


def test_oversize_and_entry_limits(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(model_store, "MAX_UNPACK_BYTES", 1)
    assert _prepare(server).state == "unsafe_archive"
    monkeypatch.setattr(model_store, "MAX_UNPACK_BYTES", 100000)
    monkeypatch.setattr(model_store, "MAX_ENTRIES", 1)
    assert _prepare(server).state == "unsafe_archive"
    monkeypatch.setattr(model_store, "MAX_ENTRIES", 10)
    assert _prepare(server).ready


def test_no_table_entry_downloads_nothing(server: Server, model_root: Path) -> None:
    result = prepare_presidio(_CONTEXT, releases=(), open_url=server.open)
    assert result.state == "unsupported_version"
    assert not server.ranges
    assert not list(model_root.rglob(".petasos-verified"))


def test_concurrent_prepares_publish_once(server: Server, model_root: Path) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _prepare(server), range(2)))
    assert all(r.ready for r in results)
    assert server.ranges == [None]
    assert len(list(model_root.rglob(".petasos-verified"))) == 1


@pytest.mark.parametrize("publication", ["archive", "directory"])
def test_crash_before_publication_resumes_without_network(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch, publication: str
) -> None:
    original = os.replace

    def crash(source: Path, destination: Path) -> None:
        if (publication == "archive" and destination.suffix == ".whl") or (
            publication == "directory" and source.is_dir()
        ):
            raise KeyboardInterrupt
        original(source, destination)

    with monkeypatch.context() as scoped:
        scoped.setattr("petasos.scanners.model_store.os.replace", crash)
        assert _prepare(server).state == "interrupted"
    assert not list(model_root.rglob(".petasos-verified"))
    assert _prepare(server).ready
    assert server.ranges == [None]


def test_unpacking_a_kept_archive_checks_the_disk_again(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stop(*args: Any, **kwargs: Any) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(presidio_model, "unpack_model", stop)
        assert _prepare(server).state == "interrupted"
    assert list(model_root.rglob("*.whl"))
    release = _release(server)
    with zipfile.ZipFile(next(model_root.rglob("*.whl"))) as wheel:
        size = sum(i.file_size for i in wheel.infolist() if i.filename.startswith(release.prefix))

    def prepare_with(free: int) -> PrepareResult:
        with monkeypatch.context() as patch:
            patch.setattr(
                "petasos.scanners.model_store.shutil.disk_usage",
                lambda path: SimpleNamespace(free=free),
            )
            return _prepare(server)

    assert prepare_with(size - 1).state == "disk_full"
    assert not list(model_root.rglob("config.cfg"))
    # Room for exactly the files is enough: nothing that fits is refused.
    assert prepare_with(size).ready
    assert server.ranges == [None]


def test_stopping_the_check_of_a_working_model_does_not_call_it_missing(
    server: Server, model_root: Path
) -> None:
    def stop(path: Path) -> None:
        raise KeyboardInterrupt

    assert _prepare(server, validate=stop).state == "interrupted"
    assert _prepare(server).ready
    stopped = _prepare(server, validate=stop)
    assert stopped.state == "check_stopped"
    assert "in place" in stopped.sentence
    assert _CONTEXT.retry_command in stopped.sentence
    assert list(model_root.rglob(".petasos-verified"))
    assert _prepare(server).ready


def test_stopping_the_removal_of_a_damaged_model_does_not_call_it_in_place(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _prepare(server).ready
    next(model_root.rglob("config.cfg")).write_bytes(b"damaged")

    def stop(path: Path) -> None:
        raise KeyboardInterrupt

    folder = presidio_model._destination(_release(server))
    with monkeypatch.context() as patched:
        patched.setattr(presidio_model, "fetch_verified", lambda *_a, **_k: stop(folder))
        assert _prepare(server).state == "interrupted"
    # Stopped again while the old copy is deleted, with the new one in place.
    with monkeypatch.context() as patched:
        patched.setattr(
            "petasos.scanners.model_store.shutil.rmtree", lambda *_a, **_k: stop(folder)
        )
        assert _prepare(server).state == "interrupted"
    assert (folder / "config.cfg").read_bytes() == b"data"
    assert _prepare(server).ready
    assert [p.name for p in folder.parent.iterdir() if p.is_dir()] == [folder.name]


def test_disk_full_has_own_state(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.ENOSPC, "synthetic disk exhaustion")

    monkeypatch.setattr(presidio_model, "fetch_verified", full)
    assert _prepare(server).state == "disk_full"


def test_a_disk_that_cannot_hold_the_model_is_named_before_the_download(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    usage = shutil.disk_usage(model_root.parent)
    # Room for the archive, and not for the model unpacked beside it.
    monkeypatch.setattr(
        shutil, "disk_usage", lambda path: usage._replace(free=len(server.data) + 10)
    )
    assert _prepare(server).state == "disk_full"
    assert not list(model_root.rglob("*.partial"))


def test_a_resumed_download_says_so_and_a_slow_one_reports_progress(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(presidio_model, "_megabytes", lambda size: size)
    monkeypatch.setattr(presidio_model, "_PROGRESS_SECONDS", 0.0)
    said: list[str] = []

    def run() -> PrepareResult:
        return prepare_presidio(
            replace(_CONTEXT, notify=said.append),
            releases=(_release(server),),
            open_url=server.open,
            validate=_loads,
        )

    server.cut = True
    assert run().state == "offline"
    said.clear()
    server.cut = False
    assert run().ready
    assert "100 MB" in said[0]
    assert f"{len(server.data)} of {len(server.data)} MB" in said[-1]


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (
            urllib.error.HTTPError("https://x.example", 403, "no", Message(), None),
            "server_refused",
        ),
        (
            urllib.error.URLError(ssl.SSLCertVerificationError("self-signed")),
            "untrusted_certificate",
        ),
        (urllib.error.URLError("no route to host"), "offline"),
    ],
)
def test_a_refusal_and_a_bad_certificate_are_not_called_offline(
    model_root: Path, server: Server, error: Exception, state: str
) -> None:
    def refuse(request: urllib.request.Request) -> Any:
        raise error

    result = prepare_presidio(
        _CONTEXT, releases=(_release(server),), open_url=refuse, validate=_loads
    )
    assert result.state == state


def test_model_directory_platform_forms(tmp_path: Path) -> None:
    assert model_directory(platform="posix", home=tmp_path, environ={}) == (
        tmp_path / ".cache" / "petasos" / "models"
    )
    assert model_directory(platform="nt", home=tmp_path, environ={}) == (
        tmp_path / "AppData" / "Local" / "petasos" / "models"
    )
    assert (
        model_directory(
            platform="nt", home=tmp_path, environ={"LOCALAPPDATA": str(tmp_path / "local")}
        )
        == tmp_path / "local" / "petasos" / "models"
    )
    assert model_directory(environ={"PETASOS_MODEL_DIR": str(tmp_path / "override")}) == (
        tmp_path / "override"
    )


def test_https_only_and_redirect_downgrade_refused() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        model_store.open_https(urllib.request.Request("http://example.test/model"))
    with pytest.raises(ValueError, match="HTTPS"):
        model_store._HTTPSRedirect().redirect_request(
            None, None, 302, "found", {}, "http://example.test/model"
        )


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("3.4.4", "3.4.1"),
        ("3.7.1", "3.7.0"),
        ("3.7.2", "3.7.1"),
        ("3.8.18", "3.8.0"),
        ("3.9.0", None),
        ("3.8.0rc1", None),
    ],
)
def test_model_range(version: str, expected: str | None) -> None:
    release = presidio_model.release_for(version)
    assert (release.version if release else None) == expected


async def test_missing_model_is_registered_and_fail_mode_applies(
    model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    from petasos.config.sections import PetasosConfig
    from petasos.pipeline import Pipeline
    from petasos.scanners import presidio
    from petasos.scanners.registry import BuildContext, compose

    # Package presence is a probe seam; the scanner and pipeline are real.
    monkeypatch.setattr(presidio, "_REQUIRED_PACKAGES", ())
    monkeypatch.setattr(presidio_model, "prepared_model", lambda: None)
    config = PetasosConfig()
    scanners = replace(
        config.scanners, prompt_guard=replace(config.scanners.prompt_guard, enabled="off")
    )
    cases: tuple[tuple[Literal["open", "degraded", "closed"], bool], ...] = (
        ("open", True),
        ("degraded", False),
        ("closed", False),
    )
    for mode, safe in cases:
        configured = replace(config, scanners=scanners, fail_mode=mode)
        composition = compose(configured, BuildContext(allow_model_download=False))
        status = next(s for s in composition.statuses if s.id == "presidio")
        assert status.state == "unavailable"
        assert not status.missing  # installed, never the quietly absent case
        scanner = next(s for s in composition.scanners if s.name == "presidio")
        assert isinstance(scanner, presidio.PresidioScanner)
        result = await Pipeline(composition.scanners, config=configured).inspect(
            "A plain sentence"
        )
        assert result.safe is safe
        assert any("model" in (r.error or "") for r in result.scanner_results)


def test_busy_setup_is_distinct_from_offline_and_can_retry(
    server: Server, model_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = presidio_model._destination(_release(server))
    lock = path.with_name(path.name + ".lock")
    with model_store.model_lock(lock), monkeypatch.context() as scoped:
        scoped.setattr(
            presidio_model, "model_lock", lambda path: model_store.model_lock(path, timeout=0.01)
        )
        assert _prepare(server).state == "busy"
        assert not server.ranges
    assert _prepare(server).ready


def test_process_death_before_archive_move_releases_lock_and_resumes(
    server: Server, model_root: Path
) -> None:
    import subprocess
    import sys
    import textwrap

    code = textwrap.dedent(
        """\
        import os, sys, urllib.request
        from dataclasses import replace
        from petasos.scanners import model_store, presidio_model
        from petasos.scanners.prepare import PrepareContext
        presidio_model.installed_spacy = lambda: "3.8.18"
        release = replace(presidio_model.RELEASES[-1], sha256=sys.argv[2])
        original = os.replace
        def crash(source, destination):
            if str(destination).endswith(".whl"):
                os._exit(77)
            original(source, destination)
        model_store.os.replace = crash
        def transport(request):
            request.full_url = sys.argv[1]
            direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            return direct.open(request, timeout=2)
        presidio_model.prepare_presidio(
            PrepareContext(), releases=(release,), open_url=transport, validate=lambda path: None
        )
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code, server.url, _release(server).sha256],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 77, result.stdout + result.stderr
    assert not list(model_root.rglob(".petasos-verified"))
    assert list(model_root.rglob("*.partial"))
    server.ranges.clear()
    assert _prepare(server).ready
    assert not server.ranges
