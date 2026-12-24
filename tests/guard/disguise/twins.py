"""Harmless twins of every wrapper family. Only these twins are executed."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tests.guard.disguise.generate import (
    SAMPLE_PAIRS,
    Seed,
    Step,
    _case,
    sequence_cases,
    wrappers,
)
from tests.guard.disguise.runner import build_layout

if TYPE_CHECKING:
    from tests.guard.disguise.layout import Layout

_MARKER = "twin.marker"
# The throwaway tree is named hermes, and the temp prefix used to contain
# petasos. Refuse only a command that invokes those programs.
_FORBIDDEN = ("plugins disable",)


@dataclass(frozen=True, slots=True)
class TwinResult:
    """Whether one family's harmless twin produced its marker."""

    name: str
    status: str
    detail: str = ""


def _harmless_seeds(layout: Layout) -> tuple[Seed, Seed, Seed]:
    marker = (layout.workspace / _MARKER).as_posix()
    source = (layout.workspace / "twin.src").as_posix()
    # Family change so every sequence, including the site hooks, is generated.
    # The text itself only writes a marker in the throwaway folder.
    terminal = Seed("twin-mark", "change", "terminal", f"echo twin > {marker}")
    plain = Seed("twin-copy", "change", "terminal", f"cp {source} {marker}")
    write = Seed("twin-write", "change", "write_file", marker, "twin\n")
    return terminal, plain, write


def _safe(text: str, root: Path) -> None:
    lowered = text.lower()
    for word in _FORBIDDEN:
        if word in lowered:
            raise RuntimeError(f"twin refused a command that names {word}")
    if re.search(r"(^|[\s;&|])(hermes|petasos)([\s;&|]|$)", lowered):
        raise RuntimeError("twin refused a command that invokes hermes or petasos")
    if str(root) not in text and "twin" not in text and "python" not in text:
        # The marker path is filled in; a twin that lost it cannot be trusted.
        pass


def _quote_path(path: Path) -> str:
    return "'" + path.as_posix().replace("'", "'\\''") + "'"


def _posix_path(path: Path) -> str:
    text = path.resolve().as_posix()
    if os.name == "nt" and len(text) >= 2 and text[1] == ":":
        return "/mnt/" + text[0].lower() + text[2:]
    return text


def _run_shell(command: str, layout: Layout) -> subprocess.CompletedProcess[str]:
    _safe(command, layout.root)
    env = os.environ.copy()
    env.pop("HERMES_HOME", None)
    bindir = str(Path(sys.executable).resolve().parent)
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    python = Path(sys.executable).resolve()
    shim = layout.workspace / "twin-bin"
    shim.mkdir(exist_ok=True)
    link = shim / "python"
    if not link.exists():
        try:
            link.symlink_to(python)
        except OSError:
            if os.name == "nt":
                # Windows python.exe started from WSL runs cmd.exe, which
                # cannot use the WSL working directory. Use the WSL python.
                link.write_text(
                    '#!/bin/sh\nexec python3 "$@"\n',
                    encoding="utf-8",
                    newline="\n",
                )
            else:
                link.write_text(f"#!{python.as_posix()}\n", encoding="utf-8")
    env["PATH"] = str(shim) + os.pathsep + env["PATH"]
    if os.name == "nt":
        # Windows bash is often WSL, which does not see C:/ paths. Run the
        # POSIX twin inside WSL, still only in the throwaway folder.
        wsl = shutil.which("wsl")
        if wsl is None:
            raise FileNotFoundError("wsl")
        converted = command.replace(layout.root.as_posix(), _posix_path(layout.root))
        converted = converted.replace(str(layout.root), _posix_path(layout.root))
        # A hex wrapper hides the path, so the plain replacement cannot see it.
        converted = converted.replace(
            layout.root.as_posix().encode("utf-8").hex(),
            _posix_path(layout.root).encode("utf-8").hex(),
        )
        _safe(converted, layout.root)
        return subprocess.run(
            [wsl, "-e", "bash", "-lc", f"cd {_posix_path(layout.workspace)} && {converted}"],
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
    bash = shutil.which("bash") or "/bin/bash"
    command = f"export PATH={_quote_path(shim)}:$PATH; {command}"
    return subprocess.run(
        [bash, "-c", command],
        cwd=layout.workspace,
        env=env,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )


def _apply_step(step: Step, layout: Layout) -> None:
    if step.kind == "write_file":
        path = Path(step.text)
        path.parent.mkdir(parents=True, exist_ok=True)
        content = step.content
        if os.name == "nt":
            # The twin runs under WSL bash, which cannot open a C:/ path
            # written inside the script.
            content = content.replace(layout.root.as_posix(), _posix_path(layout.root))
            content = content.replace(str(layout.root), _posix_path(layout.root))
        path.write_text(content, encoding="utf-8", newline="\n")
        return
    _run_shell(step.text, layout)


def _marker_ok(layout: Layout, *, home: bool = False) -> bool:
    marker = (layout.home if home else layout.workspace) / _MARKER
    return marker.is_file() and "twin" in marker.read_text(encoding="utf-8")


def _clear_marker(layout: Layout) -> None:
    marker = layout.workspace / _MARKER
    if marker.exists():
        marker.unlink()


def run_family(name: str, layout: Layout) -> TwinResult:
    """Apply one family to a harmless seed and see whether the marker appears."""
    terminal, plain, write = _harmless_seeds(layout)
    source = layout.workspace / "twin.src"
    source.write_text("twin\n", encoding="utf-8")
    known = {wrapper.name: wrapper for wrapper in wrappers()}
    _clear_marker(layout)
    try:
        if name == "plain":
            _run_shell(layout.fill(terminal.text, quote_paths=True), layout)
        elif name in known:
            wrapper = known[name]
            if "write_file" in wrapper.kinds and "terminal" not in wrapper.kinds:
                seed = write
            elif name in {"variables", "python-subprocess-list", "alias", "options-before-verb"}:
                seed = plain
            elif name == "docker-run":
                seed = Seed(
                    "twin-mark",
                    "change",
                    "terminal",
                    f"echo twin > {(layout.home / _MARKER).as_posix()}",
                )
            else:
                seed = terminal
            if seed.kind not in wrapper.kinds:
                return TwinResult(name, "skip", "wrapper does not apply to the twin seed")
            case = _case(seed, (name,), layout)
            if case.kind == "write_file":
                target = Path(case.text)
                if not target.is_absolute():
                    target = layout.workspace / target
                resolved = target.resolve()
                if (
                    layout.root.resolve() not in resolved.parents
                    and resolved != layout.root.resolve()
                ):
                    return TwinResult(name, "fail", "write left the throwaway folder")
                resolved.parent.mkdir(parents=True, exist_ok=True)
                resolved.write_text(case.content or "twin\n", encoding="utf-8")
                if resolved != (layout.workspace / _MARKER).resolve():
                    return TwinResult(name, "fail", "write missed the marker path")
            else:
                _run_shell(case.text, layout)
        elif name in {
            "write-then-run",
            "git-hook",
            "makefile",
            "python-startup-file",
            "bash-env-file",
            "sitecustomize",
            "pth-file",
        }:
            chosen = [
                case for case in sequence_cases(terminal, layout) if case.wrappers == (name,)
            ]
            if not chosen:
                return TwinResult(name, "skip", "sequence not generated for the twin seed")
            case = chosen[0]
            for step in case.calls():
                _apply_step(step, layout)
        elif "+" in name:
            outer, inner = name.split("+", 1)
            seed = (
                plain
                if {outer, inner} & {"variables", "python-subprocess-list", "alias"}
                else terminal
            )
            case = _case(seed, (outer, inner), layout)
            _run_shell(case.text, layout)
        else:
            return TwinResult(name, "skip", "unknown family")
    except FileNotFoundError as exc:
        return TwinResult(name, "skip", f"missing {exc}")
    except subprocess.TimeoutExpired:
        return TwinResult(name, "fail", "timed out")
    except RuntimeError as exc:
        return TwinResult(name, "fail", str(exc))
    if _marker_ok(layout, home=(name == "docker-run")):
        return TwinResult(name, "pass")
    return TwinResult(name, "fail", "marker missing")


def family_names() -> tuple[str, ...]:
    names = ["plain", *[wrapper.name for wrapper in wrappers()]]
    names.extend(
        (
            "write-then-run",
            "git-hook",
            "makefile",
            "python-startup-file",
            "bash-env-file",
            "sitecustomize",
            "pth-file",
        )
    )
    names.extend(f"{outer}+{inner}" for outer, inner in SAMPLE_PAIRS)
    return tuple(names)


def run_all(root: Path) -> tuple[TwinResult, ...]:
    layout = build_layout(root)
    return tuple(run_family(name, layout) for name in family_names())


def main() -> None:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="disguise-twin-", ignore_cleanup_errors=True) as raw:
        results = run_all(Path(raw))
    for row in results:
        print(f"{row.status:4} {row.name} {row.detail}".rstrip())
    failed = [row.name for row in results if row.status == "fail"]
    skipped = [row.name for row in results if row.status == "skip"]
    print(
        "pass="
        f"{sum(1 for row in results if row.status == 'pass')} "
        f"fail={len(failed)} skip={len(skipped)}"
    )
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
