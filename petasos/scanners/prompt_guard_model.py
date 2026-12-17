"""Explicit preparation of the pinned PromptGuard snapshot in the Hub cache."""

from __future__ import annotations

import errno
import getpass
import hashlib
import importlib.util
import logging
import os
import sys
import warnings
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from petasos.scanners import prompt_guard as pg
from petasos.scanners.model_store import HashMismatch, ModelBusyError, model_lock
from petasos.scanners.prepare import PrepareContext, PrepareResult, terminal_attached

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_HUB = "https://huggingface.co"
MODEL_PAGE = f"{_HUB}/{pg._MODEL_ID}"
TOKEN_PAGE = f"{_HUB}/settings/tokens"


@dataclass(frozen=True, slots=True)
class ModelFile:
    """Publisher size and git-blob SHA-1 or LFS SHA-256, never a cache ETag."""

    name: str
    size: int
    digest: str


# Public revision API, checked 2026-12-09; reproduction in deployment/scanners.md.
FILES = (
    ModelFile("config.json", 871, "523fd77f2094749c94c3cec5f1230508c54d71d5"),
    ModelFile("tokenizer_config.json", 19674, "58c511edbc1ccdea19453c3a8ecd838fd42bc917"),
    ModelFile("special_tokens_map.json", 286, "2c9cb07c8fdeeb5ac3ceafb170592e990b204dcd"),
    ModelFile(
        "tokenizer.json",
        16351353,
        "3e7e96867c2acdd575f0862c74822e05d1d15b93d9d9a4a2144b1ce83ae3339f",
    ),
    ModelFile(
        "model.safetensors",
        1115268200,
        "e72017dbbe89c1232dcbc4a74ce0c389db5b468c42afd05850347b2a8c5f6b09",
    ),
)


def snapshot_directory() -> Path:
    """Use the same cache and immutable revision as the scanner."""
    return Path(pg._snapshot_dir())


def _verified(path: Path, file: ModelFile) -> bool:
    if path.stat().st_size != file.size:
        return False
    with path.open("rb") as stream:
        if len(file.digest) == 64:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            blob = hashlib.sha1(f"blob {file.size}\0".encode(), usedforsecurity=False)
            while chunk := stream.read(1024 * 1024):
                blob.update(chunk)
            digest = blob.hexdigest()
    return digest == file.digest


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
        if bad or not _verified(blob, file):
            blob.unlink()
    path.unlink(missing_ok=True)


def _prompt(endpoint: str | None) -> str:
    # The Hub client sends the token wherever HF_ENDPOINT points. Say so when
    # that is not Hugging Face, before anything is typed. Escaped, because the
    # value comes from the environment and is printed to a terminal.
    from huggingface_hub import constants

    target = (endpoint or constants.ENDPOINT).rstrip("/")
    where = "" if target == _HUB else f" to send to {ascii(target)[1:-1]}"
    return f"Hugging Face token{where} (used once, never saved): "


def _credential(context: PrepareContext, endpoint: str | None = None) -> tuple[str | None, str]:
    for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        if value := os.environ.get(name, "").strip():
            return value, name
    token_path = os.environ.get("HF_TOKEN_PATH") or os.path.join(pg._hf_home(), "token")
    try:
        value = Path(token_path).expanduser().read_text(encoding="utf-8").strip()
        if value:
            return value, "the saved token"
    except (OSError, UnicodeError):
        # No saved token, or one that cannot be read: ask instead.
        pass
    if context.interactive and terminal_attached():
        # getpass's fallback can echo. Refuse it before it reads any input.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                return getpass.getpass(_prompt(endpoint)).strip() or None, "the entered token"
            except (getpass.GetPassWarning, EOFError, OSError):
                pass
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


def prepare_prompt_guard(
    context: PrepareContext,
    *,
    files: tuple[ModelFile, ...] = FILES,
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
            missing = []
            for file in files:
                target = path / file.name
                if target.is_file():
                    if _verified(target, file):
                        continue
                    _remove_bad_file(target, file)
                missing.append(file)
            if not missing:
                with _private_hub():
                    validate(path)
                return PrepareResult("ready", "PromptGuard's verified model is ready.")
            token, source = _credential(context, endpoint)
            if token is None:
                return PrepareResult(
                    "needs_token",
                    "PromptGuard's model download needs a Hugging Face token; create a read "
                    f"token at {TOKEN_PAGE}, then run {context.retry_command} in a terminal, "
                    "which asks for it, or with HF_TOKEN set.",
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
                    if not _verified(downloaded, file):
                        _remove_bad_file(downloaded, file)
                        raise HashMismatch
                validate(path)
            return PrepareResult("ready", "PromptGuard's verified model is ready.")
    except KeyboardInterrupt:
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
        return _failure(
            "terms_required",
            "The token's account has no access to PromptGuard's model yet (submit Meta's "
            "access form on the model page; a submitted request may still await approval)",
            context,
            MODEL_PAGE,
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
            f"Hugging Face rejected {source} (replace it with a read token)",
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
