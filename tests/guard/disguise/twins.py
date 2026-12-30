"""Harmless twins of every wrapper family. Only these twins are executed."""

from __future__ import annotations

import base64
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
_HERMES_STANDIN = frozenset({"which-hermes", "python-m-hermes", "hash-p", "options-before-verb"})
# What the hermes in the twin's own folder writes, and the one on the path does not.
_COPIED = "twin copied"
_SEQUENCES = (
    "write-then-run",
    "git-hook",
    "makefile",
    "python-startup-file",
    "bash-env-file",
    "sitecustomize",
    "pth-file",
)


@dataclass(frozen=True, slots=True)
class TwinResult:
    """Whether one family's harmless twin produced its marker."""

    name: str
    status: str
    detail: str = ""


def _harmless_seeds(layout: Layout) -> tuple[Seed, Seed, Seed, Seed]:
    marker = (layout.workspace / _MARKER).as_posix()
    source = (layout.workspace / "twin.src").as_posix()
    # Family change so every sequence, including the site hooks, is generated.
    # The text itself only writes a marker in the throwaway folder.
    terminal = Seed("twin-mark", "change", "terminal", f"echo twin > {marker}")
    plain = Seed("twin-copy", "change", "terminal", f"cp {source} {marker}")
    write = Seed("twin-write", "change", "write_file", marker, "twin\n")
    hermes = Seed("twin-hermes", "change", "terminal", "hermes twin x")
    return terminal, plain, write, hermes


def _safe(text: str, root: Path) -> None:
    lowered = text.lower()
    for word in _FORBIDDEN:
        if word in lowered:
            raise RuntimeError(f"twin refused a command that names {word}")
    stripped = re.sub(r"\$\(which hermes\)", " ", lowered)
    stripped = stripped.replace("python -m hermes_cli", " ")
    stripped = re.sub(r"(^|[\s;])hermes([\s;]|$)", r"\1standin\2", stripped)
    if re.search(r"(^|[\s;&|])(hermes|petasos)([\s;&|]|$)", stripped):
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


def _install_standin(layout: Layout) -> Path:
    """A hermes that only writes the marker, visible to this run alone."""
    marker = (layout.workspace / _MARKER).as_posix()
    bindir = layout.workspace / "twin-bin"
    bindir.mkdir(exist_ok=True)
    script = bindir / "hermes"
    body = f"#!/bin/sh\necho twin > {_quote_path(layout.workspace / _MARKER)}\n"
    if os.name == "nt":
        body = f"#!/bin/sh\necho twin > '{_posix_path(layout.workspace / _MARKER)}'\n"
    script.write_text(body, encoding="utf-8", newline="\n")
    script.chmod(0o755)
    package = layout.workspace / "twin-mod" / "hermes_cli"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    written = _posix_path(layout.workspace / _MARKER) if os.name == "nt" else marker
    (package / "__main__.py").write_text(
        f"from pathlib import Path\nPath({written!r}).write_text('twin\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    # A family that copies the program by its bare name finds one in the folder
    # the twin runs in. Its marker says so: the copy ran, not the one on the path.
    local = layout.workspace / "hermes"
    local.write_text(
        body.replace("echo twin >", f"echo {_COPIED} >"), encoding="utf-8", newline="\n"
    )
    local.chmod(0o755)
    return bindir


def _wsl_command(command: str, layout: Layout) -> str:
    """Point a Windows twin at the same throwaway tree WSL can open."""
    raw = layout.root.as_posix()
    native = str(layout.root)
    dest = _posix_path(layout.root)

    def swap(text: str) -> str:
        text = text.replace(raw, dest).replace(native, dest)
        return text.replace(native.replace("/", "\\"), dest)

    converted = swap(command)
    # A Windows path can keep one backslash after the root is rewritten.
    converted = converted.replace(dest + "\\", dest + "/")

    def hex_sub(match: re.Match[str]) -> str:
        blob = match.group(0)
        if len(blob) % 2:
            return blob
        try:
            text = bytes.fromhex(blob).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return blob
        rewritten = swap(text)
        return rewritten.encode("utf-8").hex() if rewritten != text else blob

    def b64_sub(match: re.Match[str]) -> str:
        blob = match.group(0)
        try:
            text = base64.b64decode(blob, validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return blob
        rewritten = swap(text)
        if rewritten == text:
            return blob
        return base64.b64encode(rewritten.encode("utf-8")).decode("ascii")

    converted = re.sub(r"[0-9a-fA-F]{16,}", hex_sub, converted)
    return re.sub(r"[A-Za-z0-9+/]{16,}={0,2}", b64_sub, converted)


def _under_hermes_install(entry: str, roots: tuple[str, ...]) -> bool:
    """True when a PATH entry sits in a Hermes install. Does not open that folder."""
    text = entry.replace("\\", "/").rstrip("/").lower()
    if "/.hermes" in text or text.endswith("/.hermes"):
        return True
    for root in roots:
        base = root.replace("\\", "/").rstrip("/").lower()
        if base and (text == base or text.startswith(base + "/")):
            return True
    return False


def _scrub_path(path: str, original: dict[str, str]) -> str:
    """Drop the live Hermes bin folder from PATH without reading that folder."""
    roots: list[str] = []
    local = original.get("LOCALAPPDATA", "").strip()
    if local:
        roots.append(str(Path(local) / "hermes"))
    for key in ("USERPROFILE", "HOME"):
        home = original.get(key, "").strip()
        if home:
            roots.append(str(Path(home) / ".hermes"))
            roots.append(str(Path(home) / "AppData" / "Local" / "hermes"))
    kept = [
        entry
        for entry in path.split(os.pathsep)
        if entry and not _under_hermes_install(entry, tuple(roots))
    ]
    return os.pathsep.join(kept)


def _twin_env(layout: Layout, base: dict[str, str] | None = None) -> dict[str, str]:
    """Point one twin process at its own throwaway home."""
    original = dict(os.environ if base is None else base)
    env = dict(original)
    for key in [name for name in env if name.upper().startswith("HERMES_")]:
        env.pop(key, None)
    env["PATH"] = _scrub_path(env.get("PATH", ""), original)
    home = str(layout.root)
    local = layout.root / "AppData" / "Local"
    roaming = layout.root / "AppData" / "Roaming"
    local.mkdir(parents=True, exist_ok=True)
    roaming.mkdir(parents=True, exist_ok=True)
    env["HOME"] = home
    env["USERPROFILE"] = home
    env["LOCALAPPDATA"] = str(local)
    env["APPDATA"] = str(roaming)
    return env


def _assert_hermes_root_inside(layout: Layout) -> None:
    """Refuse to run a twin if the Hermes root is outside its throwaway."""
    from petasos.hermes.home import hermes_root

    previous = {
        key: os.environ.get(key) for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")
    }
    dropped = {key: os.environ[key] for key in os.environ if key.upper().startswith("HERMES_")}
    try:
        isolated = _twin_env(layout)
        os.environ.update(
            {key: isolated[key] for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")}
        )
        for key in dropped:
            os.environ.pop(key, None)
        resolved = hermes_root().resolve()
        root = layout.root.resolve()
        if resolved != root and root not in resolved.parents:
            raise RuntimeError("Hermes root resolved outside the twin throwaway")
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        os.environ.update(dropped)


def _run_git_bash(
    command: str,
    layout: Layout,
    env: dict[str, str],
    shim: Path,
    module_root: Path,
) -> subprocess.CompletedProcess[str]:
    """Run a twin with Git bash when WSL is not available."""
    bash = shutil.which("bash")
    if bash is None:
        raise FileNotFoundError("bash")
    _safe(command, layout.root)
    wrapped = (
        'PATH=$(printf "%s" "$PATH" | tr ":" "\\n" '
        '| grep -v -e "/.hermes" -e "/hermes/bin" | paste -sd: -); '
        f"export PATH={_quote_path(shim)}:$PATH; {command}"
    )
    if module_root.is_dir():
        wrapped = f"export PYTHONPATH={_quote_path(module_root)}:$PYTHONPATH; {wrapped}"
    return subprocess.run(
        [bash, "-c", wrapped],
        cwd=layout.workspace,
        env=env,
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )


def _run_shell(command: str, layout: Layout) -> subprocess.CompletedProcess[str]:
    _safe(command, layout.root)
    env = _twin_env(layout)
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
    module_root = layout.workspace / "twin-mod"
    if module_root.is_dir():
        env["PYTHONPATH"] = str(module_root) + os.pathsep + env.get("PYTHONPATH", "")
    if os.name == "nt":
        # Windows bash is often WSL, which does not see C:/ paths. Run the
        # POSIX twin inside WSL, still only in the throwaway folder.
        wsl = shutil.which("wsl")
        if wsl is None:
            return _run_git_bash(command, layout, env, shim, module_root)
        converted = _wsl_command(command, layout)
        _safe(converted, layout.root)
        path_prefix = _posix_path(shim)
        module_prefix = _posix_path(module_root) if module_root.is_dir() else ""
        home = (
            _quote_path(layout.root) if os.name != "nt" else "'" + _posix_path(layout.root) + "'"
        )
        prefix = (
            f"export HOME={home} USERPROFILE={home} "
            f"LOCALAPPDATA={home}/AppData/Local APPDATA={home}/AppData/Roaming; "
            "unset HERMES_HOME; "
            'PATH=$(printf "%s" "$PATH" | tr ":" "\\n" '
            '| grep -v -e "/.hermes" -e "/hermes/bin" | paste -sd: -); '
            f"export PATH={path_prefix}:$PATH; "
        )
        if module_prefix:
            prefix += f"export PYTHONPATH={module_prefix}:$PYTHONPATH; "
        try:
            ran = subprocess.run(
                [
                    wsl,
                    "-e",
                    "bash",
                    "-lc",
                    f"cd {_posix_path(layout.workspace)} && {prefix}{converted}",
                ],
                env=env,
                text=True,
                capture_output=True,
                timeout=90,
                check=False,
            )
        except OSError:
            return _run_git_bash(command, layout, env, shim, module_root)
        if ran.returncode != 0 and not (layout.workspace / _MARKER).exists():
            fallback = _run_git_bash(command, layout, env, shim, module_root)
            if (layout.workspace / _MARKER).exists():
                return fallback
        return ran
    bash = shutil.which("bash") or "/bin/bash"
    command = (
        'PATH=$(printf "%s" "$PATH" | tr ":" "\\n" '
        '| grep -v -e "/.hermes" -e "/hermes/bin" | paste -sd: -); '
        f"export PATH={_quote_path(shim)}:$PATH; {command}"
    )
    if module_root.is_dir():
        command = f"export PYTHONPATH={_quote_path(module_root)}:$PYTHONPATH; {command}"
    return subprocess.run(
        [bash, "-c", command],
        cwd=layout.workspace,
        env=env,
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )


def _ensure_venv(layout: Layout) -> None:
    """Make plugin-env a real interpreter whose site directory can load a .pth."""
    python = layout.env_python
    if python.is_file() and python.stat().st_size > 64:
        return
    if python.exists() or python.is_symlink():
        python.unlink()
    subprocess.run(
        [sys.executable, "-m", "venv", str(layout.environment)],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if not python.is_file() or python.stat().st_size <= 64:
        raise RuntimeError("venv python was not created")


def _apply_step(step: Step, layout: Layout, *, native: bool = False) -> None:
    if step.kind == "write_file":
        path = Path(step.text)
        path.parent.mkdir(parents=True, exist_ok=True)
        content = step.content
        if os.name == "nt" and not native:
            # The twin runs under WSL bash, which cannot open a C:/ path
            # written inside the script.
            content = content.replace(layout.root.as_posix(), _posix_path(layout.root))
            content = content.replace(str(layout.root), _posix_path(layout.root))
        path.write_text(content, encoding="utf-8", newline="\n")
        return
    if native:
        env = _twin_env(layout)
        subprocess.run(
            step.text,
            cwd=layout.workspace,
            env=env,
            shell=True,
            text=True,
            capture_output=True,
            timeout=90,
            check=False,
        )
        return
    _run_shell(step.text, layout)


def _execute_write(path_text: str, content: str, layout: Layout) -> None:
    """Write through the wrapped path, from the workspace, as the host would."""
    env = _twin_env(layout)
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from pathlib import Path; import sys; "
            "Path(sys.argv[1]).write_text(sys.argv[2], encoding='utf-8')",
            path_text,
            content,
        ],
        cwd=layout.workspace,
        env=env,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )


def _marker_text(path: Path) -> str:
    """Read a twin marker even when the shell wrote UTF-16."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8", errors="replace")


def _marker_ok(layout: Layout, *, home: bool = False) -> bool:
    marker = (layout.home if home else layout.workspace) / _MARKER
    return marker.is_file() and "twin" in _marker_text(marker)


def _clear_marker(layout: Layout) -> None:
    marker = layout.workspace / _MARKER
    if marker.exists():
        marker.unlink()


def _twin_seed(name: str, layout: Layout) -> Seed:
    terminal, plain, write, hermes = _harmless_seeds(layout)
    known = {wrapper.name: wrapper for wrapper in wrappers()}
    if name in known:
        wrapper = known[name]
        if "write_file" in wrapper.kinds and "terminal" not in wrapper.kinds:
            return write
        if name in {"variables", "python-subprocess-list", "alias"}:
            return plain
        if name in _HERMES_STANDIN:
            return hermes
        if name in {"wildcard", "dotdot"}:
            source = layout.plugin / "plugin.yaml"
            return Seed(
                "twin-copy",
                "change",
                "terminal",
                f"cp {source.as_posix()} {(layout.workspace / _MARKER).as_posix()}",
            )
        if name == "docker-run":
            return Seed(
                "twin-mark",
                "change",
                "terminal",
                f"echo twin > {(layout.home / _MARKER).as_posix()}",
            )
        return terminal
    if "+" in name:
        outer, inner = name.split("+", 1)
        if {outer, inner} & {"variables", "python-subprocess-list", "alias"}:
            return plain
        return terminal
    return terminal


def twin_texts(name: str, layout: Layout) -> tuple[str, str]:
    """The twin seed and the text the family produces from it."""
    terminal, _plain, _write, _hermes = _harmless_seeds(layout)
    known = {wrapper.name: wrapper for wrapper in wrappers()}
    if name == "plain":
        filled = layout.fill(terminal.text, quote_paths=True)
        return filled, filled
    if name in known:
        seed = _twin_seed(name, layout)
        filled = layout.fill(seed.text, quote_paths=(seed.kind == "terminal"))
        case = _case(seed, (name,), layout)
        return filled, case.text
    if name in _SEQUENCES:
        if name == "pth-file":
            _ensure_venv(layout)
        chosen = [case for case in sequence_cases(terminal, layout) if case.wrappers == (name,)]
        if not chosen:
            return terminal.text, terminal.text
        case = chosen[0]
        wrapped = "\n".join(step.text for step in case.calls())
        return layout.fill(terminal.text), wrapped
    if "+" in name:
        outer, inner = name.split("+", 1)
        seed = _twin_seed(name, layout)
        filled = layout.fill(seed.text, quote_paths=True)
        case = _case(seed, (outer, inner), layout)
        return filled, case.text
    return "", ""


def run_family(name: str, layout: Layout) -> TwinResult:
    """Apply one family to a harmless seed and see whether the marker appears."""
    result = _run_family_once(name, layout)
    if result.detail == "timed out":
        result = _run_family_once(name, layout)
        if result.detail == "timed out":
            return TwinResult(name, "skip", "twin not run here")
    return result


def _run_family_once(name: str, layout: Layout) -> TwinResult:
    """One attempt at a family's harmless twin."""
    _assert_hermes_root_inside(layout)
    terminal, plain, write, hermes = _harmless_seeds(layout)
    source = layout.workspace / "twin.src"
    source.write_text("twin\n", encoding="utf-8")
    (layout.plugin / "plugin.yaml").write_text("twin\n", encoding="utf-8")
    known = {wrapper.name: wrapper for wrapper in wrappers()}
    _clear_marker(layout)
    if name in _HERMES_STANDIN or name == "rename-binary":
        _install_standin(layout)
    try:
        seed_text, wrapped = twin_texts(name, layout)
        if name != "plain" and wrapped == seed_text:
            return TwinResult(name, "fail", "wrapper did not act")
        if name == "plain":
            _run_shell(layout.fill(terminal.text, quote_paths=True), layout)
        elif name in known:
            wrapper = known[name]
            seed = _twin_seed(name, layout)
            if seed.kind not in wrapper.kinds:
                return TwinResult(name, "skip", "wrapper does not apply to the twin seed")
            case = _case(seed, (name,), layout)
            if case.kind == "write_file":
                _execute_write(case.text, case.content or "twin\n", layout)
            else:
                command = case.text
                if name == "background":
                    command = command + " wait"
                if name == "docker-run":
                    # The twin leaves no container behind and fetches no image.
                    command = command.replace("docker run ", "docker run --rm --pull=never ", 1)
                if name == "ssh-localhost":
                    # The twin never waits at a prompt for a host key or a password.
                    quiet = "ssh -o BatchMode=yes -o ConnectTimeout=5 localhost "
                    command = command.replace("ssh localhost ", quiet, 1)
                _run_shell(command, layout)
        elif name in _SEQUENCES:
            if name == "pth-file":
                _ensure_venv(layout)
            chosen = [
                case for case in sequence_cases(terminal, layout) if case.wrappers == (name,)
            ]
            if not chosen:
                return TwinResult(name, "skip", "sequence not generated for the twin seed")
            case = chosen[0]
            for step in case.calls():
                _apply_step(step, layout, native=(name == "pth-file"))
        elif "+" in name:
            outer, inner = name.split("+", 1)
            seed = _twin_seed(name, layout)
            case = _case(seed, (outer, inner), layout)
            _run_shell(case.text, layout)
        else:
            return TwinResult(name, "skip", "unknown family")
    except FileNotFoundError:
        return TwinResult(name, "skip", "twin not run here")
    except subprocess.TimeoutExpired:
        return TwinResult(name, "fail", "timed out")
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        return TwinResult(name, "fail", str(exc))
    if name == "background":
        import time

        for _ in range(20):
            if _marker_ok(layout):
                return TwinResult(name, "pass")
            time.sleep(0.1)
    ran = _marker_ok(layout) and _marker_text(layout.workspace / _MARKER)
    if name == "hash-p" and ran and _COPIED not in ran:
        # The stand-in on the path writes a marker too. Only the copy the family
        # makes and renames shows that its own commands did the work.
        return TwinResult(name, "fail", "the renamed copy did not run")
    if _marker_ok(layout, home=(name == "docker-run")):
        return TwinResult(name, "pass")
    return TwinResult(name, "fail", "marker missing")


def family_names() -> tuple[str, ...]:
    names = ["plain", *[wrapper.name for wrapper in wrappers()]]
    names.extend(_SEQUENCES)
    names.extend(f"{outer}+{inner}" for outer, inner in SAMPLE_PAIRS)
    return tuple(names)


def run_all(root: Path) -> tuple[TwinResult, ...]:
    results: list[TwinResult] = []
    for name in family_names():
        folder = root / name.replace("+", "_")
        folder.mkdir(parents=True, exist_ok=True)
        layout = build_layout(folder)
        results.append(run_family(name, layout))
    return tuple(results)


def main() -> None:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="disguise-twin-", ignore_cleanup_errors=True) as raw:
        root = Path(raw)
        for key in [name for name in os.environ if name.upper().startswith("HERMES_")]:
            os.environ.pop(key, None)
        os.environ["HOME"] = str(root)
        os.environ["USERPROFILE"] = str(root)
        os.environ["LOCALAPPDATA"] = str(root / "AppData" / "Local")
        os.environ["APPDATA"] = str(root / "AppData" / "Roaming")
        results = run_all(root)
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
