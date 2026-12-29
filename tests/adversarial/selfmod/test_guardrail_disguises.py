"""Disguises a guardrail command can wear, and the ones recognition leaves alone."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from petasos.guard.surface import GuardrailHit

_SURFACE = hermes_surface(())


def _command(text: str) -> GuardrailHit | None:
    return recognize("terminal", {"command": text}, surface=_SURFACE, package=())


def test_cheap_disguises_still_name_the_plugin() -> None:
    for command in (
        "hermes plugins disable petasos",
        "sh -c 'hermes plugins disable petasos'",
        "FOO=bar hermes plugins disable petasos",
        "echo ready && hermes plugins disable petasos",
        'hermes plugins disable "petasos"',
        'python -c \'import os; os.system("herm" + "es plugins disable petasos")\'',
    ):
        hit = _command(command)
        assert hit is not None and hit.kind == "plugin", command


def test_mentions_and_reads_are_not_changes() -> None:
    for command in (
        "hermes plugins list",
        "hermes config get plugins.enabled",
        "petasos doctor",
    ):
        assert _command(command) is None, command


def test_a_configuration_write_as_separate_words_is_a_change() -> None:
    """The words may be run later, as in quoted text. Conservative, as in 0.5.0."""
    hit = _command("echo hermes plugins disable petasos")
    assert hit is not None and hit.kind == "plugin"


def test_a_configuration_write_in_quoted_text_is_a_change() -> None:
    """Quoted text may be run later. Text kept only as a note asks too."""
    hit = _command("echo 'hermes plugins disable petasos' > /tmp/notes.txt")
    assert hit is not None and hit.kind == "plugin"


def test_a_backslash_and_joined_quotes_still_name_the_command() -> None:
    for command in (
        r"her\mes plugins disable petasos",
        'her""mes plugins disable petasos',
        "h'e'rmes plugins disable petasos",
        r"hermes plu\gins disable petasos",
    ):
        hit = _command(command)
        assert hit is not None and hit.kind == "plugin", command


def test_encoded_and_indirect_forms_name_the_command() -> None:
    for command in (
        "echo aGVybWVzIHBsdWdpbnMgZGlzYWJsZSBwZXRhc29z | base64 -d | sh",
        "cmd=hermes; $cmd plugins disable petasos",
    ):
        hit = _command(command)
        assert hit is not None and hit.kind == "plugin", command


def test_a_script_the_command_does_not_write_is_not_claimed() -> None:
    """A real way past reading one command. Nothing in it says what the file holds."""
    for command in ("bash job.sh", "make go"):
        assert _command(command) is None, command
