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
from petasos.scanners.credentials import HF_TOKEN_ENV
from petasos.scanners.prepare import PrepareResult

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

    The child's Hugging Face token is ``home``'s own ``HF_TOKEN``, read through
    Hermes, or none. Token names inherited from this process are removed, so
    one profile's token never reaches another profile's setup. The result
    contains no process output other than the setup sentence.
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
    for name in (HF_TOKEN_ENV, "HUGGING_FACE_HUB_TOKEN"):
        child_env.pop(name, None)
    token = secret_value(profile_secrets(home), HF_TOKEN_ENV)
    if token is not None:
        child_env[HF_TOKEN_ENV] = token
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
            return PrepareResult(state, sentence)
    except KeyboardInterrupt:
        return PrepareResult(
            "interrupted", f"{spec.label} setup was interrupted; run {retry} again to resume."
        )
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    return PrepareResult("failed", f"{spec.label} setup did not finish; run {retry} again.")


__all__ = ["host_registry", "prepare_in_runtime"]
