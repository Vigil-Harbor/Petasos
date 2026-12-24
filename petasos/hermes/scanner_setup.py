"""Bind scanner setup and model policy to Hermes, without backend host detection."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

from petasos.hermes.environment import runtime_python
from petasos.hermes.host import profile_secrets
from petasos.hermes.invocation import command
from petasos.hermes.settings import secret_value
from petasos.scanners.credentials import HF_TOKEN_ENV, HUB_TOKEN_ENV, shown_host
from petasos.scanners.model_check import file_matches
from petasos.scanners.prepare import PrepareResult, terminal_attached

_HUB = "https://huggingface.co"

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from petasos.model import Scanner
    from petasos.scanners.registry import BuildContext, ScannerSpec


def host_registry(registry: tuple[ScannerSpec, ...]) -> tuple[ScannerSpec, ...]:
    """Keep the single composition path, supplying a host's no-download policy."""

    def bind(spec: ScannerSpec) -> ScannerSpec:
        original = spec.build

        def build(section: object, context: BuildContext) -> Scanner:
            return original(section, replace(context, allow_model_download=False))

        return replace(spec, build=build)

    return tuple(bind(spec) for spec in registry)


def _withheld(endpoint: str, retry: str) -> str:
    return (
        f"HF_ENDPOINT points at {shown_host(endpoint)} and not at {_HUB}, and Petasos does not "
        f"send Hermes's {HF_TOKEN_ENV} there; unset HF_ENDPOINT, or run {retry} in a terminal "
        "and enter a token for that server."
    )


def before_packages(home: Path, spec: ScannerSpec) -> PrepareResult | str | None:
    """What a setup still needs, asked before anything is installed.

    PromptGuard's model needs a token. Without one its packages would be
    installed alone, and Hermes would hold tool calls for a check that cannot
    run. A terminal is asked for it here, and the token typed is returned for
    :func:`prepare_in_runtime`. A result is the reason to stop.
    """
    if spec.id != "prompt_guard":
        return None
    from petasos.scanners import prompt_guard
    from petasos.scanners.prompt_guard_model import (
        MODEL_PAGE,
        TOKEN_PAGE,
        ask_for_token,
        snapshot_directory,
    )

    endpoint = os.environ.get("HF_ENDPOINT", "").strip().rstrip("/")
    try:
        # The files and not just their names: a damaged one has to be downloaded.
        folder = snapshot_directory()
        if all(file_matches(folder / file.name, file) for file in prompt_guard.MODEL_FILES):
            return None
    except OSError:
        pass
    secrets = profile_secrets(home, (HF_TOKEN_ENV,))
    # Unknown is not absent: the setup itself then says what it needs.
    if secrets is None:
        return None
    mirror = endpoint not in ("", _HUB)
    if not mirror and secret_value(secrets, HF_TOKEN_ENV) is not None:
        return None
    needs = (
        "PromptGuard's model needs a Hugging Face read token from an account that Meta has "
        f"given access to it. Ask for access at {MODEL_PAGE}, wait until that page says you "
        f"have it, and create the token at {TOKEN_PAGE}."
    )
    if terminal_attached():
        if mirror:
            first = (
                f"HF_ENDPOINT points at {shown_host(endpoint)}, so PromptGuard's model is "
                "downloaded from there, and the token you enter is sent there. Enter a token "
                "for that server."
            )
        else:
            first = needs
        print(
            f"{first} Nothing is installed before you enter it. If you have no token, press "
            "Ctrl-C.",
            file=sys.stderr,
            flush=True,
        )
        if (typed := ask_for_token(endpoint)) is not None:
            return typed
    retry = command(f"scanner add {spec.id}", home=home)
    if mirror:
        # Setting HF_TOKEN would not help: it is never sent anywhere else.
        return PrepareResult(
            "needs_token",
            f"PromptGuard was not added, and nothing was changed. {_withheld(endpoint, retry)}",
        )
    return PrepareResult(
        "needs_token",
        f"PromptGuard was not added, and nothing was changed. {needs} Then set Hermes's "
        f"{HF_TOKEN_ENV} and run {retry}, or run it in a terminal, which asks for the token.",
    )


@contextmanager
def _child_answers_first() -> Iterator[None]:
    """Let the setup process answer the first Ctrl-C.

    The terminal sends it to both processes, and only the child knows what is
    finished. The second one stops this process as usual.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = signal.getsignal(signal.SIGINT)

    def wait(*_: object) -> None:
        signal.signal(signal.SIGINT, signal.default_int_handler)

    # A handler and not SIG_IGN, which the child would inherit.
    signal.signal(signal.SIGINT, wait)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


def prepare_in_runtime(
    home: Path, spec: ScannerSpec, *, typed: str | None = None, env: dict[str, str] | None = None
) -> PrepareResult:
    """Run setup in the newly committed Python; stdin and stderr retain the terminal.

    PromptGuard's child gets ``home``'s own ``HF_TOKEN``, read through Hermes,
    when ``HF_ENDPOINT`` is unset or the Hub; other children get none. A token
    ``typed`` for this setup goes wherever the person was told it goes. Token
    names inherited from this process are removed, so one profile's token never
    reaches another profile's setup. The result contains no process output
    other than the setup sentence.
    """
    retry = command(f"scanner add {spec.id}", home=home)
    if spec.prepare is None:
        return PrepareResult("ready", f"{spec.label} needs no additional preparation.")
    runtime = runtime_python(home)
    if runtime is None:
        return PrepareResult(
            "runtime_missing", f"The new Python environment was not found; run {retry} again."
        )
    child_env = dict(os.environ if env is None else env)
    child_env.pop("PYTHONPATH", None)
    child_env["PYTHONNOUSERSITE"] = "1"
    for name in (HF_TOKEN_ENV, HUB_TOKEN_ENV):
        child_env.pop(name, None)
    # Only PromptGuard downloads, and the stored token goes only to the Hub
    # itself. For a mirror in HF_ENDPOINT, the child's prompt names the mirror
    # before a token is typed.
    endpoint = child_env.get("HF_ENDPOINT", "").strip().rstrip("/")
    withheld = False
    if spec.id == "prompt_guard":
        token = typed or secret_value(profile_secrets(home, (HF_TOKEN_ENV,)), HF_TOKEN_ENV)
        if token is not None and (typed or endpoint in ("", _HUB)):
            child_env[HF_TOKEN_ENV] = token
        else:
            withheld = token is not None
    try:
        with _child_answers_first():
            result = subprocess.run(
                [
                    str(runtime.python),
                    "-I",
                    "-m",
                    "petasos",
                    "scanner",
                    "prepare",
                    spec.id,
                    "--json",
                    "--retry-command",
                    retry,
                ],
                env=child_env,
                stdout=subprocess.PIPE,
                text=True,
                check=False,
                timeout=1800,
            )
        payload = json.loads(result.stdout)
        state, sentence = payload["state"], payload["sentence"]
        if (
            isinstance(state, str)
            and isinstance(sentence, str)
            and sentence
            and len(sentence.splitlines()) == 1
            and result.returncode == (0 if state == "ready" else 2)
        ):
            if withheld and state == "needs_token":
                sentence = _withheld(endpoint, retry)
            if typed:
                # The child read it from its environment, and names it by that.
                sentence = sentence.replace(f"the {HF_TOKEN_ENV} token", "the entered token")
            return PrepareResult(state, sentence)
    except KeyboardInterrupt:
        # Stopped before the child answered, so whether the model is there is unknown.
        return PrepareResult(
            "stopped", f"{spec.label} setup was stopped; run {retry} again to finish it."
        )
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    return PrepareResult("failed", f"{spec.label} setup did not finish; run {retry} again.")


__all__ = ["before_packages", "host_registry", "prepare_in_runtime"]
