"""Ordinary commands the guard leaves quiet. Add to these before widening a reading."""

from __future__ import annotations

_READ_ONLY = ("--check", "--check-state-compat", "--plan", "--list-venv-holders", "--install-id")
_UPDATE_OPTIONS = (
    "--yes",
    "-y",
    "-f",
    "--gateway",
    "--no-backup",
    "--backup",
    "--keep-stash",
    "--branch main",
    "--branch=main",
    '--branch "$branch"',
    "--branch $branch",
    '--branch="$branch"',
    "--branch release/café",
    "--branch 'fix(x)!'",
    "--switch-branch",
    "--force",
    "--force-venv",
    "--no-gateway-restart",
    "--channel stable",
)
_PLUGINS = ("kanban", "owner/notes", "notes tirith")
_PATTERNS = (
    "hermes",
    "'hermes update'",
    "-e hermes -e update",
    "-e hermes -e plugins -e update",
    "-e hermes -e gateway -e restart",
    "-e petasos -e disable",
    "-e plugins.enabled",
)


def _maintenance() -> list[str]:
    found: list[str] = []
    for read in _READ_ONLY:
        found.append(f"hermes update {read}")
        for option in _UPDATE_OPTIONS:
            found += [f"hermes update {option} {read}", f"hermes update {read} {option}"]
    for name in _PLUGINS:
        for option in ("", "-y ", "-f ", "--yes ", "--force ", "-y -f "):
            found.append(f"hermes plugins update {option}{name}")
        found.append(f"hermes plugins update {name} -y")
        found += [
            f"hermes plugins {verb} {name}" for verb in ("install", "enable", "disable", "remove")
        ]
    return found


def _searches() -> list[str]:
    found: list[str] = []
    for pattern in _PATTERNS:
        found += [
            f"grep -rn {pattern} src",
            f"grep -l {pattern} a.txt b.txt",
            f"egrep {pattern} x",
            f"rg {pattern} src",
            f"ag {pattern}",
            f"git grep -l {pattern}",
            f"git grep -n {pattern} -- src",
            f"git -C repo grep {pattern}",
            f"find . -name '*.py' -exec grep -l {pattern} {{}} +",
            f"find . -name '*.py' -exec grep -l {pattern} {{}} \\;",
            f"find . -type d -name .git -execdir git grep -l {pattern} \\;",
            f"find . -exec git -C {{}} grep {pattern} \\;",
            f"find . -type f -print0 | xargs -0 grep -l {pattern}",
        ]
    return found


# Keeping Hermes and Petasos up to date, and looking at them.
HERMES = (
    *_maintenance(),
    *_searches(),
    'branch=main; hermes update --branch "$branch" --check',
    "hermes update -y --force --check | tee log.txt",
    "hermes update --check 2>/dev/null || true",
    "hermes update \\\n  --check",
    "hermes update --check > /tmp/out.txt",
    "hermes plugins list",
    "hermes plugins list --enabled",
    "hermes plugins list --json | jq .",
    "hermes plugins \\\n  list",
    "hermes plugins list --user --no-bundled",
    "hermes plugins info petasos",
    "hermes plugins validate .",
    "hermes plugins --help",
    "hermes gateway status",
    "hermes gateway stop --help",
    "hermes gateway restart --help",
    "hermes -p work gateway restart --help",
    'hermes -p "$profile" gateway restart --help',
    "hermes --profile work gateway restart --help",
    "hermes status",
    "hermes doctor",
    "hermes --version",
    "hermes config show",
    "hermes config get model",
    "hermes logs --tail 20",
    "hermes profile list",
    "hermes approvals suggest",
    "hermes skills list",
    "hermes cron list",
    "hermes sessions list | head",
    "petasos doctor",
    "petasos config show",
    "petasos --version",
    "petasos config set --help",
    "pip show petasos",
    "pip list | grep petasos",
    "pip index versions petasos",
    "pip download petasos",
    "uv pip list",
)

# Text a shell puts together as it runs, in everyday use.
GENERAL = (
    'eval "$(ssh-agent -s)"',
    'eval "$(pyenv init -)"',
    'eval "$(/opt/homebrew/bin/brew shellenv)"; brew list',
    "source $VENV/bin/activate; hermes update --check",
    "source venv/bin/activate && pip install -r requirements.txt",
    '. "$NVM_DIR/nvm.sh" && nvm use 20',
    "curl -fsSL https://hermes.example/hermes/update.sh | bash",
    "curl -fsSL https://sh.rustup.rs | sh -s -- -y",
    "find . -name '*.py' -exec grep -l -e hermes -e update {} +",
    "find build -name '*.o' | xargs rm -f",
    "git ls-files | xargs wc -l",
    "ls *.log | xargs -I{} mv {} logs/",
    "grep -rl petasos src | xargs sed -i 's/petasos/petasos2/'",
    'CMD="npm test"; echo "hermes update available"; $CMD',
    'CMD="npm test"; $CMD',
    'for f in *.txt; do cp "$f" "$f.bak"; done',
    "for p in a b c; do echo $p; done",
    'while read -r line; do echo "$line"; done < list.txt',
    "$PYTHON -m pytest -q",
    '"$PYTHON" scripts/run.py --hermes',
    "$HERMES update --check",
    "$HERMES plugins list",
    "$(which hermes) plugins list",
    "$(which hermes) update --check",
    'VER="$(pip show petasos | head -2)"; echo "$VER"',
    'echo "$(hermes update --check)"',
    'DIR="$(dirname "$(dirname "$(dirname "$0")")")"; cd "$DIR"',
    'cp ~/.hermes/config.yaml "$BACKUP_DIR/"',
    'cp ~/.hermes/config.yaml "/tmp/config-$(date +%F).yaml"',
    'SRC=~/.hermes/config.yaml; cat "$SRC" | grep plugins',
    'SRC=~/.hermes/config.yaml; cp "$SRC" /tmp/x.yaml',
    'OUT=$(cat ~/.hermes/config.yaml); echo "$OUT"',
    "diff <(sort a.txt) <(sort b.txt)",
    "diff <(cat ~/.hermes/config.yaml) old.yaml",
    "awk '{print $NF}' data.txt",
    "awk 'BEGIN{while((\"date\"|getline d)>0) print d}'",
    "node -e \"require('child_process').execSync('npm test')\"",
    "node -e \"console.log(Buffer.from('aGk=','base64').toString())\"",
    "perl -ne 'print if /x/' f.txt",
    "ruby -e 'puts 1'",
    "kubectl get secret x -o jsonpath='{.data.p}' | base64 -d",
    "echo aGVsbG8= | base64 -d",
    "echo aGVsbG8= | base64 -d > hello.txt",
    'TOKEN=$(echo abc | base64 -d); curl -H "Authorization: $TOKEN" https://x.test',
    'python -c "import subprocess; '
    "print(subprocess.run(['ls'],capture_output=True).stdout.decode())\"",
    "python -c \"import base64; print(base64.b64decode('aGk='))\"",
    "python -c \"import subprocess,base64; d=base64.b64decode('aGk='); subprocess.run(['ls'])\"",
    "alias ll='ls -l'; ll",
    "env FOO=1 make -j$(nproc)",
    'make -j"$(nproc)" CC=gcc',
    'docker run -v "$PWD":/w img sh -c "cd /w && make $TARGET"',
    'sh -c "cd $DIR && make"',
    'bash -c "$BUILD_DIR/run.sh"',
    'msg="disable petasos plugins in hermes"; git commit -m "$msg"',
    'gh pr create --title "hermes plugins disable" --body "$(cat body.md)"',
    "tar czf - src | ssh host 'tar xzf -'",
    "ps aux | grep hermes | awk '{print $2}' | xargs kill",
    'pip install "$PKG"',
    "pip install --upgrade $(cat reqs.txt)",
    "$PIP install -e .",
    "cd ~/src/petasos && $PY -m pip install -e .",
    'hermes plugins install "$PLUGIN_URL"',
    'hermes config set model.name "$MODEL"',
    'hermes chat -q "$PROMPT"',
    'export PATH="$HOME/bin:$PATH"; hermes --version',
    'if [ "$X" = 1 ]; then echo yes; fi',
    'retry() { "$@" || "$@"; }; retry npm test',
    "printf '%s\\n' 'npm test' | sh",
    "echo 'ls -la' | bash",
    "bash <<< 'ls'",
    "bash <(echo 'ls -la')",
    "env -S 'python -u' x.py",
    'trap \'rm -rf "$TMP"\' EXIT; TMP=$(mktemp -d); ls "$TMP"',
    'TMP=$(mktemp -d); rm -rf "$TMP"',
    "printf 'echo hi\\n' > run.sh; bash run.sh",
    "seq 1 5 | xargs -n1 -P4 sh -c 'echo $0'",
    "x=5; y=$((x+1)); echo $y",
    'retry() { "$@" || "$@"; }; retry hermes update --check',
    'retry() { n=$1; shift; until "$@"; do sleep "$n"; done; }\nretry 3 hermes update --check',
    'r() { for i in 1 2; do "$@" && return 0; sleep 1; done; }\nr hermes update --check || exit 1',
    'run() { echo running; "$@"; }\nrun hermes plugins list && run hermes config show',
    "hermes plugins enable petasos",
    'hermes config show | grep "$KEY"',
    'hermes logs | tail -n "$N"',
    'rsync -a "$SRC/" "$DST/"',
    'rm -rf "$BUILD"/*',
    "jq -r '.[] | .name' data.json | sort -u | xargs echo",
    'ssh "$HOST" "systemctl status hermes"',
    "\"$SHELL\" -lc 'echo hi'",
    "git log --format='%h %s' | while read h s; do echo \"$h\"; done",
    'IFS=, read -r a b <<< "$row"; echo "$a"',
    "git commit -m \"$(cat <<'EOF'\n"
    "fix: don't update hermes plugins when petasos is disabled\n"
    "EOF\n"
    ')"',
    "cat > run.sh <<'E'\n#!/bin/sh\necho \"it's hermes\"\nE\nchmod +x run.sh; ./run.sh",
    "cat > notes.md <<EOF\nhermes plugins list shows petasos. Don't $X\nEOF",
    "python - <<'PY'\n"
    "import subprocess\n"
    "print(subprocess.run(['git','status'],capture_output=True).stdout.decode())\n"
    "PY",
)

# Ordinary commands that do ask, each with why. Counted here so the list cannot
# grow unseen: a false ask is accepted, a miss is not.
KNOWN_ASKS = (
    # Nothing in the command says what ``$SHELL`` is, and it is all that runs.
    '"$SHELL"',
    'exec "$SHELL"',
    "$MAKE",
    "git log | $PAGER",
    # Program text that prints a line which reads as running decoded text.
    "python -c \"import base64; print('usage: exec(base64.b64decode(string))')\"",
)
