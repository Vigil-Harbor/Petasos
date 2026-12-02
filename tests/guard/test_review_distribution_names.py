"""Package removal distinguishes exact distributions from built artifacts."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.guard.surface import CommandRule, GuardrailSurface


@pytest.mark.parametrize("runner", ["pip", "pip3", "python -m pip", "uv pip", "pipx"])
@pytest.mark.parametrize("name", ["petasos-2fa", "petasos_2fa", "petasos.2fa", "petasos-2026"])
def test_uninstall_of_another_distribution_is_not_a_change(
    tmp_path: Path, runner: str, name: str
) -> None:
    assert (
        recognize(
            "terminal", {"command": f"{runner} uninstall {name}"}, environ={}, cwd=str(tmp_path)
        )
        is None
    )


@pytest.mark.parametrize(
    "name",
    [
        "petasos",
        "PETASOS",
        "petasos==1.2",
        "petasos[all]",
        "petasos-1.2-py3-none-any.whl",
        "petasos-1.2.tar.gz",
    ],
)
def test_exact_distribution_and_its_artifacts_still_match(tmp_path: Path, name: str) -> None:
    assert (
        recognize("terminal", {"command": f"pip uninstall {name}"}, environ={}, cwd=str(tmp_path))
        is not None
    )


@pytest.mark.parametrize("name", ["Example_Package", "example.package", "example---package"])
def test_distribution_name_uses_python_normalization(tmp_path: Path, name: str) -> None:
    surface = GuardrailSurface(
        commands=(
            CommandRule("package", ("pip", "uninstall"), "remove package", name="example-package"),
        )
    )
    assert (
        recognize(
            "terminal",
            {"command": f"pip uninstall {name}"},
            surface=surface,
            environ={},
            cwd=str(tmp_path),
        )
        is not None
    )


@pytest.mark.parametrize("source", ["./petasos-1.2", "/tmp/src/petasos-1.2/", "../petasos-0.5.0"])
def test_versioned_source_directory_still_names_the_distribution(
    tmp_path: Path, source: str
) -> None:
    assert (
        recognize("terminal", {"command": f"pip install {source}"}, environ={}, cwd=str(tmp_path))
        is not None
    )
