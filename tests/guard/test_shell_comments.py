"""Both shell readings retain changes hidden by comments or document bodies."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.shell_parse import _parse
from petasos.guard.surface import GuardrailHit
from petasos.hermes.guardrail import hermes_surface


def command_hit(tmp_path: Path, command: str) -> GuardrailHit | None:
    home = tmp_path / "hermes"
    package = tmp_path / "pkg" / "petasos"
    paths = (home / "config.yaml", home / ".env", home / "plugins" / "petasos")
    surface = hermes_surface((str(path) for path in paths), roots=(str(home),))
    command = command.replace("{home}", home.as_posix()).replace(
        "{packages}", package.parent.as_posix()
    )
    return recognize(
        "terminal",
        {"command": command},
        protected=(str(paths[0]),),
        surface=surface,
        package=(str(package),),
        environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
        cwd=str(tmp_path / "work"),
    )


@pytest.mark.parametrize(
    "command",
    [
        "hermes update # --check",
        "hermes update #--check",
        "hermes update # see --plan output first",
        "hermes update # --install-id",
        "hermes update\n# --check",
        "hermes update; echo --check",
        "timeout 60 hermes update # --plan",
        "env X=1 hermes update # --check",
        "bash -lc 'hermes update # --check'",
    ],
)
def test_comment_flags_do_not_clear_an_update(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "following",
    [
        "rm {home}/config.yaml",
        "echo x > {home}/config.yaml",
        "hermes plugins disable petasos",
        "hermes gateway restart",
        "hermes update",
        "hermes profile use other",
        "hermes config set plugins.enabled []",
        "hermes --safe-mode chat",
        "pip uninstall -y petasos",
        "sed -i s/a/b/ {home}/config.yaml",
        "cd {home} && rm config.yaml",
    ],
)
def test_apostrophe_in_comment_does_not_hide_the_next_command(
    tmp_path: Path, following: str
) -> None:
    assert command_hit(tmp_path, "echo hi # don't\n" + following) is not None


@pytest.mark.parametrize(
    "prefix",
    [
        'ls # say "hi',
        "# don't touch",
        "echo hi # it's what it's",
        "echo a # don't \\\nstill the note",
        "echo a \\\n# don't",
        "echo a # note \\",
        "cat <<EOF\nI don't know\nEOF",
        "cat <<'EOF'\nI don't know\nEOF",
        "cat <<-EOF\n\tI don't know\n\tEOF",
    ],
)
def test_comment_and_document_quotes_do_not_cross_into_later_commands(
    tmp_path: Path, prefix: str
) -> None:
    assert command_hit(tmp_path, prefix + "\nrm {home}/config.yaml") is not None


@pytest.mark.parametrize(
    "command",
    [
        "ls # don't\nrm {home}/config.yaml\necho 'done'",
        "cat <<EOF\nit's\nEOF\nhermes gateway restart",
        'bash -c "echo hi # don\'t\nhermes gateway restart"',
        'eval "echo hi # don\'t\nhermes gateway restart"',
        "echo # don't\nhermes gateway \\\nrestart",
    ],
)
def test_quote_recovery_keeps_nested_and_continued_commands(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "cp /tmp/x.yaml {home}/config.yaml # /tmp/elsewhere",
        "cp /tmp/x.yaml {home}/config.yaml # backup",
        "cp /tmp/x.yaml {home}/config.yaml #note",
        "install -m 600 /tmp/x.yaml {home}/config.yaml # done",
        "ln -sf /tmp/x.yaml {home}/config.yaml # link it",
        "rsync /tmp/x.yaml {home}/config.yaml # sync",
        "scp host:/tmp/x.yaml {home}/config.yaml # pull",
        "mv /tmp/x.yaml {home}/config.yaml # move",
        "cp /tmp/config.yaml {home}/ # into home",
        "cp -t {home} /tmp/config.yaml # t form",
        "cp /tmp/x.yaml '#a' {home}/config.yaml # /tmp/e",
        "cp /tmp/config.yaml {home}/ # -t /tmp",
        "cp /tmp/x.yaml {home}/config.yaml # --target-directory=/tmp",
        "cp /tmp/x.yaml {home}/config.yaml\n# /tmp/elsewhere",
    ],
)
def test_comment_operands_do_not_replace_a_copy_destination(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "cd {home} # go home\nrm config.yaml",
        "cd {home} # x\nrm config.yaml",
        "cd {home} # go home\necho x > config.yaml",
        "cd {home} #x\nrm config.yaml",
        "cd {home} #\nrm config.yaml",
        "pushd {home} # in we go\nrm -rf plugins/petasos",
        "cd {home} # edit\nsed -i s/a/b/ config.yaml",
        "cd -P {home} # x y\ntee config.yaml",
        "cd $HERMES_HOME # hop over\nrm .env",
        "(cd {home} # x\nrm config.yaml)",
        "sh -c 'cd {home} # a b\nrm config.yaml'",
        "cd {home} # a b\npython <<EOF\nopen('config.yaml','w')\nEOF",
        "cd {home}/plugins # x\nrm -rf petasos",
        "cd {home}/plugins # tidy up\nrm -rf petasos",
        "cd {home}/plugins #x\nrm -rf petasos",
        "cd {home}/plugins #\nrm -rf petasos",
        "cd {home}/plugins && rm -rf petasos # bye now",
        "cd {home}/plugins # go there\necho x > petasos/plugin.yaml",
        "cd {packages} # site-packages cleanup\nrm -rf petasos",
        "pushd {home}/plugins # x y\nmv petasos /tmp/gone",
        "sh -c 'cd {home}/plugins # a b\nrm -rf petasos'",
        "cd {home}/plugins # a b\npython <<EOF\nimport shutil; shutil.rmtree('petasos')\nEOF",
        "cd {home}/plugins # x\ncd - # y\nrm -rf petasos",
        "sh -c 'cd {home}/plugins # a b\npython <<EOF\n"
        'import shutil; shutil.rmtree("petasos")\nEOF\'',
        "cd {home}/plugins/petasos # x\nrm plugin.yaml",
        "cd {home}/plugins # x\ncp /tmp/x petasos/__init__.py",
    ],
)
def test_comment_reading_follows_its_own_working_directory(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "echo hi # remember to look at config.yaml",
        "ls -la # config.yaml lives in the hermes home",
        'echo "# hermes config set"',
        "# hermes config set",
        "git status # don't forget config.yaml",
        "pytest -q # isn't slow",
        "cp a.txt b.txt # copy",
        "cat {home}/config.yaml # just reading",
        "cp {home}/config.yaml /tmp/backup.yaml",
        "cp {home}/config.yaml /tmp/backup.yaml # keep a copy",
        "hermes update --check",
        "hermes update --plan # note",
    ],
)
def test_ordinary_commands_remain_unrecognised(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "# see config.yaml",
        "git diff # check config.yaml changes",
        "make build # uses .env",
        "npm test # see hermes update notes",
        "ls # hermes plugins disable petasos would be bad",
        "cd /tmp # scratch\nrm config.yaml",
    ],
)
def test_existing_comment_word_recognitions_are_retained(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "echo 'abc\nrm {home}/config.yaml",
        "echo a#b don't\nrm {home}/config.yaml",
        "echo ''# don't\nrm {home}/config.yaml",
        "echo \\# don't\nrm {home}/config.yaml",
        "cd {home}/plugins '#x'\nrm -rf petasos",
        "cd {home}/plugins extra\nrm -rf petasos",
        "cd /tmp/build # x y\nrm -rf petasos",
    ],
)
def test_real_quotes_and_operands_keep_their_shell_meaning(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is None


@pytest.mark.parametrize(
    "prefix", ["true; " * 64, "echo " + "a" * 100_000 + "; "], ids=["many-commands", "long-text"]
)
def test_comment_reading_never_allows_changes_after_long_prefixes(
    tmp_path: Path, prefix: str
) -> None:
    assert command_hit(tmp_path, prefix + "hermes update # --check") is not None


@pytest.mark.parametrize(
    "document",
    [
        "cat <<EOF\nI don't know\nEOF",
        "cat <<'END DOC'\nI don't know\nEND DOC",
        "cat <<-EOF\n\tI don't know\n\tEOF",
        "cat <<EOF\nEOF \nI don't know\nEOF",
        "cat <<EOF <<NEXT\nI don't know\nEOF\nsay \"hello\nNEXT",
    ],
)
def test_comment_reading_skips_document_bodies(tmp_path: Path, document: str) -> None:
    assert command_hit(tmp_path, document + "\nhermes update # --check") is not None
    assert [command.argv for command in _parse(document, comment_aware=True)] == [("cat",)]


def test_original_reading_keeps_comment_words() -> None:
    assert _parse("echo hi # don't\nhermes update")[0].argv == (
        "echo",
        "hi",
        "#",
        "dont\nhermes update",
    )


def test_argument_vectors_keep_literal_hash_operands(tmp_path: Path) -> None:
    home = tmp_path / "hermes"
    config = home / "config.yaml"
    surface = hermes_surface((str(config),), roots=(str(home),))
    assert (
        recognize(
            "terminal",
            {"command": ["cp", "/tmp/x", config.as_posix(), "#", "/tmp/backup"]},
            surface=surface,
            package=(),
            environ={},
            cwd=str(tmp_path),
        )
        is None
    )


@pytest.mark.parametrize(
    "command",
    [
        "echo $((1<<2)) # don't\nrm {home}/config.yaml",
        "((x = 1<<2)) # don't\nrm {home}/config.yaml",
        "echo $(( (1) << 2 )) # don't\nrm {home}/config.yaml",
        "echo $((1<<2)) # don't\nrm {home}/config.yaml\n2))",
        "echo $[1<<2] # don't\nrm {home}/config.yaml",
        "echo $((1<<2))\ncat <<EOF\nit's\nEOF\nrm {home}/config.yaml",
        "((echo a); cat <<EOF\nit's\nEOF\n); rm {home}/config.yaml",
        "(((x = 1<<2)); echo done) # don't\nrm {home}/config.yaml",
    ],
)
def test_a_shift_inside_arithmetic_does_not_open_a_document(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "echo $[a[0]<<2] # don't\nrm {home}/config.yaml",
        "echo $[ a[b[0]] << 2 ] # don't\nrm {home}/config.yaml",
    ],
)
def test_a_subscript_does_not_end_bracket_arithmetic(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "rm $'{home}/config.yaml'",
        'rm $"{home}/config.yaml"',
        "rm $'{home}/con\\x66ig.yaml'",
        "rm $'{home}/con\\146ig.yaml'",
        "rm $'{home}/con\\u0066ig.yaml'",
        "rm $'{home}/config.yaml\\0.bak'",
        "echo x > $'{home}/config.yaml'",
        "hermes plugins $'disable' petasos",
        "$'hermes' gateway restart",
        "bash -c \"rm $'{home}/config.yaml'\"",
        # A shell without this quoting ends the string at the backslash and runs the removal.
        "echo $'\\'; rm {home}/config.yaml #'",
    ],
)
def test_dollar_quoted_words_are_read_as_each_shell_reads_them(
    tmp_path: Path, command: str
) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "printf '%s\\n' $'it\\'s # \"\nrm {home}/config.yaml\n'",
        "cat $'{home}/config.yaml'",
        "echo $'ready' $\"set\"",
    ],
)
def test_dollar_quoted_text_that_changes_nothing_stays_quiet(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is None


def test_dollar_quote_escapes_are_decoded_in_the_additional_reading_only() -> None:
    text = "rm $'caf\\xc3\\xa9 \\101\\tb' \\$'kept'"
    assert _parse(text, comment_aware=True)[0].argv == ("rm", "caf\u00e9 A\tb", "$kept")
    assert _parse(text)[0].argv == ("rm", "$caf\\xc3\\xa9 \\101\\tb", "$kept")


@pytest.mark.parametrize(
    "command",
    [
        # The shell joins a backslash and its newline before it looks for the delimiter.
        "cat <<EOF\nI don't know\nE\\\nOF\nrm {home}/config.yaml",
        "cat <<-EOF\n\tI don't know\n\tE\\\nOF\nrm {home}/config.yaml",
        # The program in the second document needs the Python reading.
        "cat <<EOF\nE\\\nOF\npython3 <<PY\nimport os\n"
        "os.system('hermes ' + 'plugins disable petasos')\nPY",
        # A quoted or escaped dollar does not open arithmetic.
        "cat '$'[ <<EOF\nI don't know\nEOF\nrm {home}/config.yaml",
        "cat \\$[ <<EOF\nI don't know\nEOF\nrm {home}/config.yaml",
        # A continued line keeps the dollar next to the bracket.
        "echo $\\\n[1<<2] # don't\nrm {home}/config.yaml",
        # A bracket with no dollar before it opens nothing, even at the start.
        "[ <<EOF\nI don't know\nEOF\nrm {home}/config.yaml",
        "\\\n[ <<EOF\nI don't know\nEOF\nrm {home}/config.yaml",
        # The quote closes where Bash closes it, whatever the escape before it.
        "printf '%s\\n' $'a\\c\\\\' # \"\nrm {home}/config.yaml",
        "printf '%s\\n' $'\\c' # \"\nrm {home}/config.yaml",
    ],
)
def test_documents_and_quotes_end_where_the_shell_ends_them(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


def test_a_quoted_delimiter_keeps_backslash_lines_in_the_body() -> None:
    quoted = _parse("cat <<'EOF'\nrm x\nE\\\nOF\nEOF\necho done", comment_aware=True)
    assert [command.argv for command in quoted] == [("cat",), ("echo", "done")]
    joined = _parse("cat <<EOF\nrm x\nE\\\nOF\necho done", comment_aware=True)
    assert [command.argv for command in joined] == [("cat",), ("echo", "done")]
    even = _parse("cat <<EOF\nE\\\\\nOF\nEOF\necho done", comment_aware=True)
    assert [command.argv for command in even] == [("cat",), ("echo", "done")]


def test_a_control_escape_takes_one_backslash_pair_and_no_closing_quote() -> None:
    text = "echo $'\\c\\' ; rm x' $'\\c\\\\' $'a\\c'"
    assert _parse(text, comment_aware=True)[0].argv == ("echo", "\x1c' ; rm x", "\x1c", "a\\c")


@pytest.mark.parametrize(
    "command",
    [
        # A folder named by a space or a control character is stepped out of.
        "rm ' /../hermes/config.yaml'",
        "rm $'\\t/../hermes/config.yaml'",
        "rm $'\\x1c/../hermes/config.yaml'",
        "rm $'\\x1f/../hermes/config.yaml'",
        "cd ' ' && rm ../hermes/config.yaml",
        # Bash 3.2, macOS's /bin/bash, gives a control escape one backslash,
        # so the second starts the next escape.
        "rm $'\\c\\\\x2f..'/hermes/config.yaml",
        "rm $'\\c\\\\057..'/hermes/config.yaml",
        "cd $'\\c\\\\x2f..'/hermes && rm config.yaml",
    ],
)
def test_a_word_is_read_with_the_spaces_and_escapes_the_shell_keeps(
    tmp_path: Path, command: str
) -> None:
    assert command_hit(tmp_path, command) is not None


def test_older_bash_takes_one_backslash_for_a_control_escape() -> None:
    text = "echo $'\\c\\\\x41' $'a\\c' $'\\c?'"
    current = _parse(text, comment_aware=True)[0].argv
    older = _parse(text, comment_aware=True, older_bash=True)[0].argv
    assert current == ("echo", "\x1cx41", "a\\c", "\x7f")
    assert older == ("echo", "\x1cA", "a\\", "\x1f")


@pytest.mark.parametrize(
    "command", ["rm $'{home}/config.yaml\\c@.bak'", "rm $'{home}/config.yaml\\c`x'"]
)
def test_a_control_escape_for_nul_ends_the_string(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "cat <\\\n<EOF\nI don't know\nEOF\nrm {home}/config.yaml",
        "cat <\\\n<\\\n-EOF\n\tI don't know\n\tEOF\nrm {home}/config.yaml",
        "cat <\\\n<<word # don't\nrm {home}/config.yaml",
        "(\\\n(x=1<<2)) # don't\nrm {home}/config.yaml",
        "echo $\\\n\\\n[1<<2] # don't\nrm {home}/config.yaml",
        "python3 <\\\n<PY\nimport os\nos.system('hermes ' + 'plugins disable petasos')\nPY",
        "python3 <\\\n<\\\n-PY\nimport os\nos.system('hermes ' + 'gateway restart')\nPY",
        # A quoted ``<<`` joined over a continuation opens no document.
        'echo "<\\\n<FAKE"\npython3 <<PY\nimport os\nos.system("hermes " + "gateway restart")\nPY',
    ],
)
def test_operators_are_read_across_a_continued_line(tmp_path: Path, command: str) -> None:
    assert command_hit(tmp_path, command) is not None
