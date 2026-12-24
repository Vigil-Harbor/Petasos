"""Read every string in two checkouts' tests as a command, with each checkout's guard.

Run ``python tests/guard/compare_trees.py <base checkout> <your checkout> [commands.txt ...]``
before pushing a change to the guard. It takes about a minute. Nothing is run
and no Hermes home is read. ``QUIET`` lists what the base asks about and yours
does not, ``VAGUE`` where the base names a change and yours only says it could
not read the call, and ``CRASHED`` what your reader failed on: all three must be
empty.
``NEW`` lists what only yours asks about, to be read one by one and named in the
pull request.

An extra file holds one command per line, plain or as a JSON string.
The exit code is 1 when one of the three is not empty.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# What the guard answers when it could not read a call in full.
_NOT_READ = (
    "command nested too deeply to inspect",
    "command too long to inspect",
    "command that runs text the guard cannot read",
    "path cannot be inspected",
)


def strings(checkouts: tuple[Path, ...], extra: list[str]) -> list[str]:
    found: dict[str, None] = {}
    for file in (f for each in checkouts for f in sorted((each / "tests").rglob("*.py"))):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            text = node.value if isinstance(node, ast.Constant) else None
            if isinstance(text, str) and " " in text and len(text) < 4000:
                found[text] = None
    for name in extra:
        for line in Path(name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                found[json.loads(line) if line.startswith('"') else line] = None
    return list(found)


def read(checkout: str, home: str) -> None:
    """In a process of its own: judge the commands on stdin with this checkout's guard."""
    sys.path.insert(0, checkout)
    import petasos
    from petasos.guard.guardrail import recognize
    from petasos.hermes.guardrail import hermes_surface

    if not Path(petasos.__file__).is_relative_to(Path(checkout)):
        raise SystemExit(f"read {petasos.__file__}, not {checkout}")
    base = Path(home)
    config = str(base / "hermes" / "config.yaml")
    here = (base / "hermes").as_posix()
    env = (base / "env").as_posix()
    surface = hermes_surface(
        (config, str(base / "hermes" / "plugins" / "petasos")),
        roots=(str(base / "hermes"), str(base / "env")),
        packages=(str(base / "env"),),
    )
    # The tests fill these in themselves. Left as they are, a string says nothing.
    places = dict.fromkeys(("{config}", "{path}", "{bash}"), here + "/config.yaml")
    places |= {"{home}": here, "{plugin}": here + "/plugins/petasos", "{native}": config}
    places |= {"{env}": env, "@H": here, "@/": here + "/"}
    answers = []
    for command in json.loads(sys.stdin.buffer.read()):
        given = command
        for name, value in places.items():
            given = given.replace(name, value)
        try:
            hit = recognize(
                "terminal",
                {"command": given},
                protected=(config,),
                surface=surface,
                package=(str(base / "pkg" / "petasos"),),
                environ={"HERMES_HOME": str(base / "hermes"), "HOME": str(base)},
                cwd=str(base / "work"),
            )
            answers.append(hit and f"{hit.kind}: {hit.target}")
        except Exception as error:
            answers.append(f"CRASHED {type(error).__name__}")
    print(json.dumps(answers))


def main(before: str, yours: str, extra: list[str]) -> int:
    commands = strings((Path(before), Path(yours)), extra)
    env = {name: value for name, value in os.environ.items() if not name.startswith("HERMES_")}
    with tempfile.TemporaryDirectory(prefix="petasos-gate-") as raw:
        home = Path(raw).resolve()
        for name in (
            "hermes/plugins/petasos",
            "hermes/logs",
            "work/notes",
            "pkg/petasos",
            "env/bin",
        ):
            (home / name).mkdir(parents=True)
        (home / "hermes" / "config.yaml").touch()
        # Hermes keeps its home in one of these when nothing names it.
        env |= dict.fromkeys(("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"), str(home))
        env["PYTHONPATH"] = ""
        runs = [
            subprocess.Popen(
                [sys.executable, __file__, "--read", str(Path(tree).resolve()), str(home)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env=env,
                cwd=home,
            )
            for tree in (before, yours)
        ]
        for run in runs:
            assert run.stdin is not None
            run.stdin.write(json.dumps(commands).encode())
            run.stdin.close()
        answers = []
        for run in runs:
            assert run.stdout is not None
            answers.append(json.loads(run.stdout.read()))
            if run.wait():
                raise SystemExit("a reader failed, see above")
    rows = list(zip(commands, *answers, strict=True))
    quiet = [(c, a) for c, a, b in rows if a and not b]
    vague = [
        (c, f"{a} -> {b}")
        for c, a, b in rows
        if a and b and b.endswith(_NOT_READ) and not a.endswith(_NOT_READ)
    ]
    raised = [(c, b) for c, _, b in rows if b and b.startswith("CRASHED")]
    new = [(c, b) for c, a, b in rows if b and not a]
    for title, found in (("QUIET", quiet), ("VAGUE", vague), ("CRASHED", raised), ("NEW", new)):
        for command, answer in found:
            print(f"{title:8}{answer} | {command[:200]!a}")
    asks = [sum(bool(answer) for answer in tree) for tree in answers]
    print(f"{len(rows)} commands. The base asks {asks[0]}, yours {asks[1]}.", end=" ")
    print(f"QUIET {len(quiet)}, VAGUE {len(vague)}, CRASHED {len(raised)}, NEW {len(new)}")
    return 1 if quiet or vague or raised else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--read"]:
        read(sys.argv[2], sys.argv[3])
    elif len(sys.argv) < 3:
        raise SystemExit(
            "usage: compare_trees.py <base checkout> <your checkout> [commands.txt ...]"
        )
    else:
        raise SystemExit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
