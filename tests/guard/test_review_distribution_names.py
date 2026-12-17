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


_SCANNER_PACKAGES = ("presidio-analyzer", "presidio-anonymizer", "torch", "transformers")
_PACKAGE_RULES = (
    "pip install",
    "pip uninstall",
    "uv pip install",
    "uv pip uninstall",
    "uv add",
    "uv remove",
    "uv tool install",
    "uv tool uninstall",
    "uv tool upgrade",
)


def _package_change(tmp_path: Path, command: str) -> bool:
    hit = recognize("terminal", {"command": command}, environ={}, cwd=str(tmp_path))
    return hit is not None and hit.kind == "package"


@pytest.mark.parametrize("rule", _PACKAGE_RULES)
@pytest.mark.parametrize("name", _SCANNER_PACKAGES)
def test_each_scanner_package_command_is_a_change(tmp_path: Path, rule: str, name: str) -> None:
    assert _package_change(tmp_path, f"{rule} {name}")


@pytest.mark.parametrize(
    "command",
    [
        "pip install presidio_analyzer",
        "pip uninstall Presidio-Analyzer",
        "pip install torch==2.6",
        "pip install transformers[torch]",
        "pip install -U transformers",
        "python -m pip install torch",
        "uv pip install -U torch",
    ],
)
def test_scanner_package_spellings_are_changes(tmp_path: Path, command: str) -> None:
    assert _package_change(tmp_path, command)


@pytest.mark.parametrize("name", _SCANNER_PACKAGES)
def test_options_before_and_between_the_verbs(tmp_path: Path, name: str) -> None:
    assert _package_change(tmp_path, f"pip -q uninstall {name}")
    assert _package_change(tmp_path, f"uv tool --quiet uninstall {name}")


@pytest.mark.parametrize(
    "command", ["pip install torchvision", "pip install requests", "pip show torch"]
)
def test_other_packages_and_reads_are_not_changes(tmp_path: Path, command: str) -> None:
    assert recognize("terminal", {"command": command}, environ={}, cwd=str(tmp_path)) is None
