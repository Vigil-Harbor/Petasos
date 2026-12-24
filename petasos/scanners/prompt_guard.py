"""Share bounded PromptGuard inference across scanner copies without eager ML imports.

See docs/architecture/rationale.md, "PromptGuard loading and sharing"."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import math
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from petasos.model import (
    AVAILABILITY_CAUSE_ABSENT,
    AVAILABILITY_CAUSE_LOAD_FAILED,
    AvailabilityCause,
    Direction,
    ScanFinding,
    ScanResult,
    Severity,
)
from petasos.scanners.credentials import hf_token
from petasos.scanners.model_check import (
    SYSTEM_FILES,
    ModelFile,
    Signature,
    file_matches,
    out_of_reach,
    signature,
)

_logger = logging.getLogger(__name__)

_REQUIRED_PACKAGES: tuple[str, ...] = ("torch", "transformers")
_INSTALL_HINT = "torch or transformers not installed. pip install petasos[prompt-guard]"

_MODEL_ID = "meta-llama/Llama-Prompt-Guard-2-86M"
_MODEL_REVISION = "a8ded8e697ce7c355e395a0df51f94adb4a2fd27"
_RULE_ID = "petasos.promptguard.injection"
_BLOCK_THRESHOLD = 0.9
_MAX_TOKENS = 512
_WINDOW_CHARS = 8192

_INFER_WAIT_SECONDS = 8.0
_INFER_POLL_SECONDS = 0.05
_LOAD_RETRY_SECONDS = 30.0

# Public revision API, checked 2026-12-09; reproduction in deployment/scanners.md.
# Setup, the completeness check and the load check all read this one list.
MODEL_FILES: tuple[ModelFile, ...] = (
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
# Names a snapshot may hold besides the model's files. Another tool fetching
# the same revision into the shared cache adds the repository's own files, and
# no loader reads any of these; their bytes are not checked.
IGNORED_NAMES: frozenset[str] = SYSTEM_FILES | {
    "README.md",
    "LICENSE",
    "USE_POLICY.md",
    ".gitattributes",
}
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_WHITESPACE_RUN = re.compile(r"\s+")


@dataclass(frozen=True)
class _LoadFailure:
    message: str
    retry_at: float | None
    """Monotonic time a retry is allowed. ``None`` means latched for the process."""
    signature: Signature | None = None
    """A failed hash check: live while the snapshot keeps this signature, never latched."""


class _ScanRefused(Exception):
    """A scan that cannot run. Its message becomes ``ScanResult.error``."""


_MODEL: tuple[Any, Any] | None = None
_LOAD_ERROR: _LoadFailure | None = None
_LOAD_STARTED: float | None = None
_FALLBACK_WARNED = False
# What ``check_model`` or a load last found, for a snapshot that still has that
# signature. A load never relies on it: a load checks the files itself.
_REPORTED: tuple[str, Signature, bool] | None = None
_LOAD_LOCK = threading.Lock()
_INFER_LOCK = threading.Lock()


def _reset_for_tests() -> None:
    global _MODEL, _LOAD_ERROR, _LOAD_STARTED, _FALLBACK_WARNED, _REPORTED
    _REPORTED = None
    _MODEL = None
    _LOAD_ERROR = None
    _LOAD_STARTED = None
    _FALLBACK_WARNED = False


def _hf_home() -> str:
    # HF_HOME may be stored as a literal "~/..." path.
    home = os.environ.get("HF_HOME", "")
    return os.path.expanduser(home) if home else os.path.expanduser("~/.cache/huggingface")


def _cache_dir() -> str:
    """The hub cache the probe and the load both use.

    A documented subset of the hub's settings. ``cache_dir`` is passed explicitly
    because the hub fixes its cache constant at import, while this reads the
    environment on each call.
    """
    explicit = os.environ.get("HF_HUB_CACHE", "")
    if explicit:
        return os.path.expanduser(explicit)
    return os.path.join(_hf_home(), "hub")


def repository_directory() -> str:
    """The hub-cache folder this scanner loads from, ``snapshots`` and ``blobs`` both."""
    return os.path.join(_cache_dir(), f"models--{_MODEL_ID.replace('/', '--')}")


def _snapshot_dir() -> str:
    return os.path.join(repository_directory(), "snapshots", _MODEL_REVISION)


def _snapshot_complete() -> bool:
    # A killed download leaves a directory that looks cached, because the hub
    # writes small files first. Keying on the files lets a partial snapshot resume.
    snapshot = _snapshot_dir()
    return all(os.path.isfile(os.path.join(snapshot, file.name)) for file in MODEL_FILES)


def _snapshot_signature() -> Signature:
    # Every entry, ignored names included, so removing an extra one changes it.
    return signature(Path(_snapshot_dir()), recursive=False)


def _has_token() -> bool:
    return hf_token() is not None


def _offline() -> bool:
    return any(
        os.environ.get(flag, "").strip().lower() in _TRUTHY
        for flag in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")
    )


def _prerequisite_message(*, allow_model_download: bool = True) -> str:
    retry = (
        "petasos scanner prepare prompt_guard"
        if allow_model_download
        else "hermes petasos scanner add prompt_guard"
    )
    return (
        f"PromptGuard is installed but its model is missing: revision {_MODEL_REVISION}; "
        f"run {retry}."
    )


def _altered_message(*, allow_model_download: bool = True) -> str:
    retry = (
        "petasos scanner prepare prompt_guard"
        if allow_model_download
        else "hermes petasos scanner add prompt_guard"
    )
    return f"PromptGuard's model failed its hash check: revision {_MODEL_REVISION}; run {retry}."


_UNREADABLE = "PromptGuard's model is there but could not be read; check who may read its folder."


def _absent_message(*, allow_model_download: bool = True) -> str:
    """Why the snapshot is not complete: files are missing, or this account may not look."""
    folder = Path(_snapshot_dir())
    if out_of_reach(folder / file.name for file in MODEL_FILES):
        return _UNREADABLE
    return _prerequisite_message(allow_model_download=allow_model_download)


def _read_failure(exc: Exception, *, allow_model_download: bool) -> str:
    """What a failed read of a complete snapshot means."""
    if isinstance(exc, FileNotFoundError):
        # It went between the two looks.
        return _absent_message(allow_model_download=allow_model_download)
    return _UNREADABLE


def _window(text: str) -> str:
    """The text the model is offered: normalized, whitespace-collapsed, head only.

    Whitespace padding cannot push content out of the window, though ordinary
    words can, and the per-character
    preprocessing loop never sees more than ``_WINDOW_CHARS``.
    """
    # A lone surrogate would raise in the tokenizer and become a no-ML verdict.
    text = text.encode("utf-8", "replace").decode("utf-8")
    return _WHITESPACE_RUN.sub(" ", text).strip()[:_WINDOW_CHARS]


# _preprocess is ported from llamafirewall 1.0.3,
# llamafirewall/scanners/promptguard_utils.py (_preprocess_text_for_promptguard).
#
# Copyright (c) Meta Platforms, Inc. and affiliates.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy of
# this software and associated documentation files (the "Software"), to deal in
# the Software without restriction, including without limitation the rights to
# use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
# the Software, and to permit persons to whom the Software is furnished to do so,
# subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
# FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
# COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
# IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
# CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
def _preprocess(text: str, tokenizer: Any) -> str:
    """Re-tokenize with whitespace removed, to resist whitespace-splitting evasion."""
    global _FALLBACK_WARNED
    try:
        cleaned_text = ""
        index_map = []
        for i, char in enumerate(text):
            if not char.isspace():
                cleaned_text += char
                index_map.append(i)
        tokens = tokenizer.tokenize(cleaned_text)
        result = []
        last_end = 0
        for token in tokens:
            token_str = tokenizer.convert_tokens_to_string([token])
            start = cleaned_text.index(token_str, last_end)
            end = start + len(token_str)
            original_start = index_map[start]
            if original_start > 0 and text[original_start - 1].isspace():
                result.append(" ")
            result.append(token_str)
            last_end = end
        return "".join(result)
    except Exception as exc:
        # A silent fallback removes the defense with no visible change. The
        # exception type only: the message can carry the scanned text.
        if not _FALLBACK_WARNED:
            _FALLBACK_WARNED = True
            _logger.warning(
                "PromptGuard preprocessing fell back to raw text (%s)", type(exc).__name__
            )
        return text


def _score(text: str) -> float:
    """The injection probability for ``text``. Caller holds ``_INFER_LOCK``."""
    import torch

    holder = _MODEL
    if holder is None:
        raise RuntimeError("PromptGuard model is not loaded")
    model, tokenizer = holder
    inputs = tokenizer(
        _preprocess(text, tokenizer),
        return_tensors="pt",
        padding=True,
        truncation=True,
        max_length=_MAX_TOKENS,
    )
    with torch.inference_mode():
        logits = model(**inputs).logits
    return float(torch.softmax(logits, dim=-1)[0, -1].item())


def _load(*, local_files_only: bool) -> tuple[Any, Any]:
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    source: str
    where: dict[str, Any]
    if local_files_only:
        # The snapshot directory itself, not the repository id: by id, newer hub
        # clients make a metadata request even when every file is cached.
        source, where = _snapshot_dir(), {"token": False}
        if not os.path.isdir(source):
            raise FileNotFoundError("the PromptGuard snapshot is not in the cache")
    else:
        source = _MODEL_ID
        # False, not None: None lets the hub fall back to a saved login.
        where = {
            "revision": _MODEL_REVISION,
            "cache_dir": _cache_dir(),
            "token": hf_token() or False,
        }
    # use_safetensors: no pickle file is ever loaded.
    model = AutoModelForSequenceClassification.from_pretrained(
        source, local_files_only=local_files_only, use_safetensors=True, **where
    )
    tokenizer = AutoTokenizer.from_pretrained(source, local_files_only=local_files_only, **where)
    model.eval()
    return model, tokenizer


def _availability(
    *, allow_model_download: bool = True
) -> tuple[bool, str | None, AvailabilityCause | None]:
    if _MODEL is not None:
        return (True, None, None)
    for pkg in _REQUIRED_PACKAGES:
        if pkg in sys.modules and sys.modules[pkg] is not None:
            continue
        try:
            spec = importlib.util.find_spec(pkg)
        except Exception:
            return (False, _INSTALL_HINT, AVAILABILITY_CAUSE_ABSENT)
        if spec is None or spec.origin is None:
            return (False, _INSTALL_HINT, AVAILABILITY_CAUSE_ABSENT)
    if not allow_model_download and not _snapshot_complete():
        return (False, _absent_message(allow_model_download=False), None)
    failure = _LOAD_ERROR
    if failure is not None and failure.signature is not None:
        if _snapshot_signature() == failure.signature:
            # Cause None keeps the scanner registered, so fail_mode applies.
            return (False, failure.message, None)
    elif failure is not None and (failure.retry_at is None or time.monotonic() < failure.retry_at):
        return (False, failure.message, AVAILABILITY_CAUSE_LOAD_FAILED)
    if not _snapshot_complete():
        # Installed but unusable, not absent: the registry keeps the scanner
        # registered, so its failure reaches the fail mode instead of vanishing.
        reason = _absent_message()
        if reason == _UNREADABLE or _offline() or not _has_token():
            return (False, reason, None)
    return (True, None, None)


def extra_names(folder: Path, files: tuple[ModelFile, ...] | None = None) -> set[str]:
    """Names in a snapshot that are neither the model's nor ignored. Raises ``OSError``.

    The load check refuses a snapshot that has one, and setup uses the same
    answer before it reports ready.
    """
    expected = {file.name for file in (MODEL_FILES if files is None else files)}
    with os.scandir(folder) as entries:
        return {entry.name for entry in entries} - expected - IGNORED_NAMES


def _snapshot_matches(folder: Path) -> bool:
    """Whether the snapshot holds exactly ``MODEL_FILES``. Raises ``OSError``."""
    return not extra_names(folder) and all(
        file_matches(folder / file.name, file) for file in MODEL_FILES
    )


def _check_snapshot(*, allow_model_download: bool) -> None:
    """Refuse a snapshot whose files differ from ``MODEL_FILES``, before it is read.

    A difference found after reading the files is remembered against the
    snapshot's signature. A read error is not remembered. Caller holds
    ``_LOAD_LOCK``.
    """
    global _LOAD_ERROR, _REPORTED
    folder = Path(_snapshot_dir())
    altered = _altered_message(allow_model_download=allow_model_download)
    try:
        current = _snapshot_signature()
        matches = _snapshot_matches(folder)
    except Exception as exc:
        reason = _read_failure(exc, allow_model_download=allow_model_download)
        raise _ScanRefused(reason) from None
    if not matches:
        _LOAD_ERROR = _LoadFailure(altered, None, current)
        raise _ScanRefused(altered)
    # So a report after the load asks only for sizes and times.
    _REPORTED = (str(folder), current, True)


def _ensure_model(*, allow_model_download: bool = True) -> None:
    """Load the shared model once. Raises ``_ScanRefused`` when a scan cannot run."""
    global _MODEL, _LOAD_ERROR, _LOAD_STARTED
    if _MODEL is not None:
        return
    if not _LOAD_LOCK.acquire(blocking=False):
        started = _LOAD_STARTED
        elapsed = 0.0 if started is None else time.monotonic() - started
        raise _ScanRefused(
            f"prompt_guard warming up: first model load in progress ({elapsed:.0f}s elapsed)"
        )
    try:
        if _MODEL is not None:
            return
        # Re-checked under the lock: another copy's load can have failed since
        # this scan's own check, and the cooldown has to hold across copies.
        ok, reason, _cause = _availability(allow_model_download=allow_model_download)
        if not ok:
            raise _ScanRefused(reason or "prompt_guard unavailable")
        _LOAD_STARTED = time.monotonic()
        complete = _snapshot_complete()
        if complete:
            _check_snapshot(allow_model_download=allow_model_download)
        try:
            loaded = _load(local_files_only=complete or not allow_model_download)
        except Exception as exc:
            # huggingface_hub raises httpx errors that are not OSError when a
            # connection drops, so anything from a network-capable load retries.
            retryable = not complete or isinstance(exc, (OSError, MemoryError))
            message = f"prompt_guard load failed: {exc}"
            _LOAD_ERROR = _LoadFailure(
                message, time.monotonic() + _LOAD_RETRY_SECONDS if retryable else None
            )
            raise _ScanRefused(message) from exc
        _MODEL = loaded
        _LOAD_ERROR = None
    finally:
        _LOAD_STARTED = None
        _LOAD_LOCK.release()


def _map_score(
    score: float, duration_ms: float, threshold: float = _BLOCK_THRESHOLD
) -> ScanResult:
    """Score to verdict. Pure, so the default test lane exercises it without torch."""
    if not math.isfinite(score):
        # upstream's `score >= threshold` is false for NaN, so a broken model
        # would pass as clean.
        return ScanResult(
            scanner_name="prompt_guard",
            findings=(),
            duration_ms=duration_ms,
            error=f"prompt_guard produced a non-finite score ({score})",
        )
    findings: tuple[ScanFinding, ...] = ()
    if score >= threshold:
        findings = (
            ScanFinding(
                rule_id=_RULE_ID,
                finding_type="injection",
                severity=Severity.HIGH,
                confidence=max(0.0, min(1.0, score)),
                # Never the scanned text: findings reach audit.
                message=f"PromptGuard 2 injection score {score:.3f}",
                scanner_name="prompt_guard",
                position=None,
                matched_text=None,
            ),
        )
    return ScanResult(scanner_name="prompt_guard", findings=findings, duration_ms=duration_ms)


def _scan_sync(
    text: str, cancelled: threading.Event, *, allow_model_download: bool = True
) -> float | None:
    """Load and infer off the event loop. ``None`` means nothing to score.

    Blank input is clean before availability is consulted, so an absent backend
    reports an error only for text it would have scored.
    """
    if cancelled.is_set():
        return None
    window = _window(text)
    if not window:
        return None
    ok, reason, _cause = _availability(allow_model_download=allow_model_download)
    if not ok:
        raise _ScanRefused(reason or "prompt_guard unavailable")
    _ensure_model(allow_model_download=allow_model_download)
    deadline = time.monotonic() + _INFER_WAIT_SECONDS
    while not cancelled.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        if not _INFER_LOCK.acquire(timeout=min(_INFER_POLL_SECONDS, remaining)):
            continue
        try:
            # Cancellation may have arrived during load or lock acquisition.
            # Never spend inference capacity on that abandoned request.
            if cancelled.is_set():
                return None
            return _score(window)
        finally:
            _INFER_LOCK.release()
    if not cancelled.is_set():
        # The shared prefix makes a miss count toward the breaker; a plain error would clear
        # the streak and a wedged forward would cost every call this wait forever.
        from petasos.model import _TIMEOUT_ERROR_PREFIX

        raise _ScanRefused(
            f"{_TIMEOUT_ERROR_PREFIX}: prompt_guard inference lock not acquired "
            f"within {_INFER_WAIT_SECONDS}s"
        )
    return None


class PromptGuardScanner:
    """Detect injection with bounded, shared PromptGuard inference."""

    def __init__(
        self, *, threshold: float = _BLOCK_THRESHOLD, allow_model_download: bool = True
    ) -> None:
        """Report injection when the score is at least ``threshold``.

        Omitting ``threshold`` uses the module cutoff.
        """
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be finite and between 0 and 1")
        self._threshold = threshold
        self._allow_model_download = allow_model_download

    @property
    def name(self) -> str:
        """Return the stable scanner id."""
        return "prompt_guard"

    def availability(self) -> tuple[bool, str | None, AvailabilityCause | None]:
        """Cheap backend-presence probe. Never imports the backend."""
        return _availability(allow_model_download=self._allow_model_download)

    def model_loaded(self) -> bool:
        """Whether this process holds the model, and so needs its files no more."""
        return _MODEL is not None

    def check_model(self) -> str | None:
        """What is wrong with the downloaded model's files, or ``None``.

        Reads every file, about a gigabyte, once per snapshot signature. ``None``
        too when the model is not complete, which ``availability`` reports. A
        snapshot checked before is answered for from memory, without opening a
        file. Anything else can wait on a slow disk, so a report calls this with
        a deadline.

        With the model loaded, this is about the files the next start will read:
        scans go on from memory, whatever this says.
        """
        global _REPORTED
        if not _snapshot_complete():
            if _MODEL is None:
                return None
            return _absent_message(allow_model_download=self._allow_model_download)
        folder = _snapshot_dir()
        altered = _altered_message(allow_model_download=self._allow_model_download)
        current = _snapshot_signature()
        if _REPORTED is not None and _REPORTED[:2] == (folder, current):
            return None if _REPORTED[2] else altered
        try:
            matches = _snapshot_matches(Path(folder))
        except OSError as exc:
            return _read_failure(exc, allow_model_download=self._allow_model_download)
        _REPORTED = (folder, current, matches)
        return None if matches else altered

    async def scan(
        self,
        text: str,
        *,
        direction: Direction = "inbound",
        session_id: str | None = None,
    ) -> ScanResult:
        """Scan ``text`` and return a ScanResult (never raises).

        Both directions score identically.

        Load and inference run in a worker thread, so ``asyncio.wait_for`` in the
        pipeline can return during a slow load. Cancellation abandons queued
        inference within one lock-poll interval. An already-running load finishes
        for the next scan, and an already-running inference runs to completion;
        Python cannot interrupt either worker operation safely.
        """
        start = time.perf_counter()
        cancelled = threading.Event()

        def elapsed() -> float:
            return (time.perf_counter() - start) * 1000

        try:
            score = await asyncio.to_thread(
                _scan_sync, text, cancelled, allow_model_download=self._allow_model_download
            )
            if score is None:
                return ScanResult(scanner_name=self.name, findings=(), duration_ms=elapsed())
            return _map_score(score, elapsed(), self._threshold)
        except Exception as exc:
            return ScanResult(
                scanner_name=self.name,
                findings=(),
                duration_ms=elapsed(),
                error=str(exc),
            )
        finally:
            cancelled.set()
