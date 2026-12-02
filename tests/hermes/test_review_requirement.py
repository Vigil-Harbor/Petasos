"""Editing scanner extras preserves a valid hand-edited requirement."""

import json
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from petasos.hermes.dependencies import petasos_requirement, set_extra
from tests.hermes.test_review_install_support import isolated_home as isolated_home


@pytest.mark.parametrize("space", [" ", "\t"])
def test_scanner_edit_preserves_spaced_extras(tmp_path: Path, space: str) -> None:
    project = tmp_path / "pyproject.toml"
    project.write_text(
        "dependencies = " + json.dumps([f"petasos{space}[presidio]>=0.5,<0.6", "other==1"]) + "\n"
    )
    assert petasos_requirement(project) == (("presidio",), ">=0.5,<0.6")
    edit = set_extra(project, "prompt-guard", label="Prompt Guard", present=True)
    assert edit.changed is True
    specs = tomllib.loads(project.read_text())["dependencies"]
    requirement = Requirement(specs[0])
    assert requirement.extras == {"presidio", "prompt-guard"}
    assert str(requirement.specifier) == "<0.6,>=0.5"
    assert specs[1] == "other==1"
    set_extra(project, "presidio", label="Presidio", present=False)
    assert Requirement(tomllib.loads(project.read_text())["dependencies"][0]).extras == {
        "prompt-guard"
    }
