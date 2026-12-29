"""Explicit preparation of the pinned PromptGuard snapshot in the Hub cache."""

from __future__ import annotations

import errno
import getpass
import importlib.util
import logging
import os
import shutil
import sys
import warnings
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING

from petasos.scanners import prompt_guard as pg
from petasos.scanners.credentials import HF_TOKEN_ENV, hf_token, shown_host, token_name
from petasos.scanners.model_check import ModelFile, file_matches
from petasos.scanners.model_store import HashMismatch, ModelBusyError, model_lock
from petasos.scanners.prepare import PrepareContext, PrepareResult, terminal_attached

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_HUB = "https://huggingface.co"
MODEL_PAGE = f"{_HUB}/{pg._MODEL_ID}"
TOKEN_PAGE = f"{_HUB}/settings/tokens"
# Hermes's Hugging Face provider uses the same key, so one token serves both.
_SHARED = "the same token as Hermes's Hugging Face provider"
_NEEDS = (
    f"Under Hermes the token is {HF_TOKEN_ENV}, {_SHARED}; it needs read access to "
    "PromptGuard's gated model, and its account must have accepted the model's license"
)


def snapshot_directory() -> Path:
    """Use the same cache and immutable revision as the scanner."""
    return Path(pg._snapshot_dir())


def _remove_bad_file(path: Path, file: ModelFile) -> None:
    # A Hub snapshot entry links to this model's blobs/<digest>, which recent
    # Hub versions may in turn link into a cache-wide shared store; without
    # symlinks (normally Windows) the snapshot holds a copy. Remove the blob
    # entry when it holds the bad bytes, so the next run downloads afresh, but
    # unlink a link rather than its target, which other models may share. A
    # separate blob that still verifies is kept for the next run to copy.
    blob = snapshot_directory().parent.parent / "blobs" / file.digest
    if blob.is_symlink() or blob.is_file():
        bad = path.resolve() == blob.resolve() or not blob.exists()
        if bad or not file_matches(blob, file):
            blob.unlink()
    path.unlink(missing_ok=True)


def _redirected(path: Path) -> bool:
    """Whether a link below the hub cache leads the snapshot folder elsewhere.

    The cache itself may be a link, for one kept on another disk. The model's
    folder, ``snapshots`` and the revision folder below it are this model's
    own; reached through a link they hold someone else's files, and setup
    deletes nothing there.
    """
    cache = Path(pg._cache_dir())
    try:
        real, own = path.resolve(), cache.resolve() / path.relative_to(cache)
        return os.path.normcase(real) != os.path.normcase(own)
    except (OSError, RuntimeError, ValueError):
        # Not known to be the model's own folder.
        return True


def _remove_extra_entries(path: Path, files: tuple[ModelFile, ...]) -> None:
    # The loader hands the whole snapshot folder to the backend, which reads
    # optional files from it. Remove the entry itself, never a link's target.
    if not path.is_dir():
        return
    names = pg.extra_names(path, files)
    with os.scandir(path) as entries:
        extra = [entry for entry in entries if entry.name in names]
    for entry in extra:
        junction = getattr(entry, "is_junction", None)
        if callable(junction) and junction():
            os.rmdir(entry.path)
        elif entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path)
        else:
            os.unlink(entry.path)


def ask_for_token(endpoint: str) -> str | None:
    """Ask at the terminal, without echo, for a token to send to ``endpoint``."""
    # The Hub client sends the token wherever HF_ENDPOINT points. Say so when
    # that is not Hugging Face, before anything is typed.
    where = "" if endpoint.rstrip("/") in ("", _HUB) else f" to send to {shown_host(endpoint)}"
    # getpass's fallback can echo. Refuse it before it reads any input.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            typed = getpass.getpass(f"Hugging Face token{where} (used once, never saved): ")
        except (getpass.GetPassWarning, EOFError, OSError, KeyboardInterrupt):
            # Ctrl-C here is the answer of someone who has no token.
            return None
    return typed.strip() or None


def _credential(context: PrepareContext, endpoint: str | None = None) -> tuple[str | None, str]:
    # A saved Hub login is never read: the token comes from the seam or the prompt.
    if value := hf_token():
        return value, f"the {token_name()} token"
    if context.interactive and terminal_attached():
        from huggingface_hub import constants

        return ask_for_token(endpoint or constants.ENDPOINT), "the entered token"
    return None, ""


@contextmanager
def _private_hub() -> Iterator[None]:
    # HF_DEBUG prints a curl command containing Authorization; retry diagnostics
    # can also echo a server's response. Suppress records, warnings and streams,
    # rather than trying to redact arbitrary upstream strings after the fact.
    # HTTP transport avoids hf-xet's native on-disk diagnostics as well.
    previous = logging.root.manager.disable
    logging.disable(sys.maxsize)
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            from huggingface_hub import constants

            saved = {
                name: getattr(constants, name)
                for name in ("HF_HUB_DISABLE_XET", "HF_HUB_ENABLE_HF_TRANSFER")
                if hasattr(constants, name)
            }
            for name in saved:
                setattr(constants, name, name == "HF_HUB_DISABLE_XET")
            try:
                yield
            finally:
                for name, value in saved.items():
                    setattr(constants, name, value)
    finally:
        logging.disable(previous)


def _validate_model(path: Path) -> None:
    from huggingface_hub import constants

    del path  # The scanner's own loader reads the same snapshot directory.
    offline = constants.HF_HUB_OFFLINE
    constants.HF_HUB_OFFLINE = True
    try:
        # The load a scan will make, so "ready" means that load works.
        pg._load(local_files_only=True)
    finally:
        constants.HF_HUB_OFFLINE = offline


def _failure(
    state: str, detail: str, context: PrepareContext, page: str | None = None
) -> PrepareResult:
    # A page is named only where opening it is part of the fix.
    step = f"open {page} and run" if page else "run"
    return PrepareResult(state, f"{detail}; {step} {context.retry_command} again.")


def _ready(path: Path, files: tuple[ModelFile, ...], context: PrepareContext) -> PrepareResult:
    # The files are verified and load. The scanner also refuses extra names, so
    # ask it, or setup could say ready about a snapshot the next scan refuses.
    if pg.extra_names(path, files):
        return _failure(
            "extra_files",
            "PromptGuard's model folder holds files that are not part of the model "
            "(if that folder is a link, remove the link)",
            context,
        )
    return PrepareResult("ready", "PromptGuard's verified model is ready.")


def prepare_prompt_guard(
    context: PrepareContext,
    *,
    files: tuple[ModelFile, ...] = pg.MODEL_FILES,
    validate: Callable[[Path], None] = _validate_model,
    endpoint: str | None = None,
) -> PrepareResult:
    """Verify, resume through the Hub client, then load with Hub network denied.

    ``endpoint`` and the file/validator seams permit real-client loopback tests
    without credentials or gated weights. Never calls login or saves a token.
    """
    source = "the supplied token"
    try:
        if any(
            importlib.util.find_spec(pkg) is None
            for pkg in (*pg._REQUIRED_PACKAGES, "huggingface_hub", "sentencepiece")
        ):
            return _failure("not_installed", "Install petasos[prompt-guard] first", context)
        path = snapshot_directory()
        with model_lock(path.parent.parent / ".petasos-prepare.lock"):
            linked = _redirected(path)
            if not linked:
                _remove_extra_entries(path, files)
            missing = []
            for file in files:
                target = path / file.name
                if target.is_file():
                    if file_matches(target, file):
                        continue
                    if linked:
                        return _failure(
                            "linked_folder",
                            "PromptGuard's model folder is reached through a link and holds "
                            "a file that failed verification, which setup will not delete "
                            "(remove the link)",
                            context,
                        )
                    _remove_bad_file(target, file)
                missing.append(file)
            if not missing:
                with _private_hub():
                    validate(path)
                return _ready(path, files, context)
            token, source = _credential(context, endpoint)
            if token is None:
                return PrepareResult(
                    "needs_token",
                    "PromptGuard's model download needs a Hugging Face read token; create one "
                    f"at {TOKEN_PAGE}. Under Hermes, set Hermes's {HF_TOKEN_ENV}, {_SHARED}; "
                    f"outside Hermes, set {HF_TOKEN_ENV}. Then run {context.retry_command} "
                    "again, or run it in a terminal, which asks for the token.",
                )
            if pg._offline():
                return _failure(
                    "offline",
                    "PromptGuard setup is offline or timed out (disable offline mode to resume)",
                    context,
                )
            with _private_hub():
                from huggingface_hub import HfApi, hf_hub_download

                # The Hub maps even a 401 GatedRepo response to GatedRepoError.
                # Validate identity first so rejected credentials and gated access
                # remain separate states, without interpreting exception text.
                HfApi(endpoint=endpoint, token=token).whoami(token=token)
            # Announced outside the block above, which silences the terminal.
            context.say(
                "Downloading PromptGuard's model, about 1.1 GB; this can take a few minutes."
            )
            with _private_hub():
                for file in missing:
                    downloaded = Path(
                        hf_hub_download(
                            pg._MODEL_ID,
                            file.name,
                            revision=pg._MODEL_REVISION,
                            cache_dir=pg._cache_dir(),
                            token=token,
                            endpoint=endpoint,
                        )
                    )
                    if not file_matches(downloaded, file):
                        _remove_bad_file(downloaded, file)
                        raise HashMismatch
                validate(path)
            return _ready(path, files, context)
    except KeyboardInterrupt:
        if all((snapshot_directory() / file.name).is_file() for file in files):
            return _failure(
                "check_stopped",
                "PromptGuard's model is in place, but the check of its files was stopped",
                context,
            )
        return _failure(
            "interrupted",
            "PromptGuard setup was interrupted (files already complete are kept)",
            context,
        )
    except ModelBusyError:
        return _failure(
            "busy", "Another PromptGuard setup is running (wait for it to finish)", context
        )
    except HashMismatch:
        return _failure(
            "hash_mismatch", "A PromptGuard file failed verification and was removed", context
        )
    except ImportError:
        return _failure(
            "not_installed",
            "PromptGuard's packages could not be imported (reinstall petasos[prompt-guard])",
            context,
        )
    except Exception as exc:
        return _exception_result(exc, source, context)


def _exception_result(exc: Exception, source: str, context: PrepareContext) -> PrepareResult:
    # No arbitrary exception text escapes, including response bodies or URLs.
    from huggingface_hub.errors import (
        EntryNotFoundError,
        GatedRepoError,
        HfHubHTTPError,
        LocalEntryNotFoundError,
        OfflineModeIsEnabled,
        RevisionNotFoundError,
    )

    if isinstance(exc, (RevisionNotFoundError, EntryNotFoundError)) and not isinstance(
        exc, LocalEntryNotFoundError
    ):
        return _failure(
            "revision_unavailable",
            "PromptGuard's pinned revision is no longer served (update Petasos)",
            context,
        )
    if isinstance(exc, GatedRepoError):
        return PrepareResult(
            "terms_required",
            f"The account behind {source} has no access to PromptGuard's model yet. If you have "
            f"not asked for it, submit Meta's form at {MODEL_PAGE}. If you have, wait until that "
            "page says you have access. If it already does, use a token of type Read. "
            f"Then run {context.retry_command} again.",
        )
    # Hub 0.34 whoami re-raises requests.HTTPError rather than HfHubHTTPError;
    # Hub 1.x keeps the Hub type. Both preserve the HTTP response.
    response = getattr(exc, "response", None)
    if (
        (isinstance(exc, HfHubHTTPError) or type(exc).__module__.startswith("requests."))
        and response is not None
        and response.status_code in (401, 403)
    ):
        return _failure(
            "token_rejected",
            f"Hugging Face rejected {source} (replace it with a read token). {_NEEDS}",
            context,
            TOKEN_PAGE,
        )
    if (
        (isinstance(exc, HfHubHTTPError) or type(exc).__module__.startswith("requests."))
        and response is not None
        and (response.status_code == 429 or response.status_code >= 500)
    ):
        return _failure(
            "hub_unavailable",
            "Hugging Face is busy or unavailable (wait a few minutes; files already "
            "complete are kept)",
            context,
        )
    if (
        isinstance(
            exc, (LocalEntryNotFoundError, OfflineModeIsEnabled, TimeoutError, ConnectionError)
        )
        or type(exc).__module__.split(".")[0] in {"httpx", "httpcore", "requests", "urllib3"}
        or isinstance(exc, HfHubHTTPError)
    ):
        return _failure(
            "offline",
            "PromptGuard setup is offline or timed out (files already complete are kept)",
            context,
        )
    if isinstance(exc, (OSError, UnicodeError)):
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            return _failure(
                "disk_full",
                "PromptGuard needs more disk space (free space before retrying)",
                context,
            )
        return _failure(
            "storage_error",
            "PromptGuard files could not be saved or read (check folder access)",
            context,
        )
    return _failure(
        "invalid_model",
        "PromptGuard's verified files could not be loaded (update Petasos or reinstall its extra)",
        context,
    )


__all__ = ["prepare_prompt_guard"]
