"""Bind scanner setup and model policy to Hermes, without backend host detection."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING

from petasos.hermes.environment import runtime_python
from petasos.hermes.host import profile_secrets
from petasos.hermes.invocation import command
from petasos.hermes.settings import secret_value
from petasos.scanners.credentials import HF_TOKEN_ENV, HUB_TOKEN_ENV
from petasos.scanners.prepare import PrepareResult

_HUB = "https://huggingface.co"

if TYPE_CHECKING:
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


def prepare_in_runtime(
    home: Path, spec: ScannerSpec, *, env: dict[str, str] | None = None
) -> PrepareResult:
    """Run setup in the newly committed Python; stdin and stderr retain the terminal.

    PromptGuard's child gets ``home``'s own ``HF_TOKEN``, read through Hermes,
    when ``HF_ENDPOINT`` is unset or the Hub; other children get none. Token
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
        token = secret_value(profile_secrets(home, (HF_TOKEN_ENV,)), HF_TOKEN_ENV)
        if token is not None and endpoint in ("", _HUB):
            child_env[HF_TOKEN_ENV] = token
        else:
            withheld = token is not None
    try:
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
                sentence = (
                    f"Petasos did not send Hermes's {HF_TOKEN_ENV} to HF_ENDPOINT "
                    f"({ascii(endpoint)[1:-1]}), which is not Hugging Face; unset "
                    f"HF_ENDPOINT, or run {retry} in a terminal and enter a token for "
                    "that address."
                )
            return PrepareResult(state, sentence)
    except KeyboardInterrupt:
        return PrepareResult(
            "interrupted", f"{spec.label} setup was interrupted; run {retry} again to resume."
        )
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    return PrepareResult("failed", f"{spec.label} setup did not finish; run {retry} again.")


__all__ = ["host_registry", "prepare_in_runtime"]
