"""Tests for petasos/scanners/__init__.py import guards and _is_missing_package helper."""

from __future__ import annotations

import importlib
import logging
import re
import sys
from typing import TYPE_CHECKING, Any, get_args
from unittest.mock import patch

import pytest

from petasos.scanners import _is_missing_package

if TYPE_CHECKING:
    import types


class TestIsMissingPackage:
    def test_matches_expected_name(self) -> None:
        exc = ImportError(name="presidio_analyzer")
        assert _is_missing_package(exc, {"presidio_analyzer"}) is True

    def test_rejects_unexpected_name(self) -> None:
        exc = ImportError(name="torch")
        assert _is_missing_package(exc, {"presidio_analyzer"}) is False

    def test_rejects_none_name(self) -> None:
        exc = ImportError("broken")
        assert _is_missing_package(exc, {"presidio_analyzer"}) is False

    def test_rejects_submodule(self) -> None:
        exc = ImportError(name="presidio_analyzer.submodule")
        assert _is_missing_package(exc, {"presidio_analyzer"}) is False


@pytest.fixture()
def _reimport_scanners() -> Any:
    """Restore both module cache and parent binding after a clean reimport."""
    saved = dict(sys.modules)
    parent = sys.modules["petasos"]
    scanners = vars(parent)["scanners"]
    try:
        yield
    finally:
        sys.modules.clear()
        sys.modules.update(saved)
        # Restore parent bindings as well as sys.modules so dotted imports see the same package.
        vars(parent)["scanners"] = scanners


@pytest.mark.usefixtures("_reimport_scanners")
class TestImportGuardIntegration:
    @staticmethod
    def _reload_scanners() -> types.ModuleType:
        key = "petasos.scanners"
        sys.modules.pop(key, None)
        for k in list(sys.modules):
            if k.startswith("petasos.scanners.") and k != "petasos.scanners.minimal":
                sys.modules.pop(k, None)
        return importlib.import_module(key)

    def test_broken_extra_reraises(self) -> None:
        original_import = __import__

        def selective_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if "prompt_guard" in name and "scanners" in name:
                raise ImportError(name="not_a_backend_dep")
            return original_import(name, *args, **kwargs)

        sys.modules.pop("petasos.scanners", None)
        sys.modules.pop("petasos.scanners.prompt_guard", None)
        with (
            patch("builtins.__import__", side_effect=selective_import),
            pytest.raises(
                ImportError,
            ) as exc_info,
        ):
            importlib.import_module("petasos.scanners")
        assert getattr(exc_info.value, "name", None) == "not_a_backend_dep"

    def test_bare_importerror_reraises(self) -> None:
        original_import = __import__

        def selective_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if "prompt_guard" in name and "scanners" in name:
                raise ImportError("broken dependency")
            return original_import(name, *args, **kwargs)

        sys.modules.pop("petasos.scanners", None)
        sys.modules.pop("petasos.scanners.prompt_guard", None)
        with (
            patch("builtins.__import__", side_effect=selective_import),
            pytest.raises(
                ImportError,
                match="broken dependency",
            ),
        ):
            importlib.import_module("petasos.scanners")

    def test_missing_extra_removes_from_all(self) -> None:
        original_import = __import__

        def selective_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if "prompt_guard" in name and "scanners" in name:
                raise ImportError(name="torch")
            return original_import(name, *args, **kwargs)

        sys.modules.pop("petasos.scanners", None)
        sys.modules.pop("petasos.scanners.prompt_guard", None)
        with patch("builtins.__import__", side_effect=selective_import):
            mod = importlib.import_module("petasos.scanners")
            assert "PromptGuardScanner" not in mod.__all__
            assert "MinimalScanner" in mod.__all__

    def test_missing_extra_logs_debug(self, caplog: pytest.LogCaptureFixture) -> None:
        original_import = __import__

        def selective_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if "prompt_guard" in name and "scanners" in name:
                raise ImportError(name="torch")
            return original_import(name, *args, **kwargs)

        sys.modules.pop("petasos.scanners", None)
        sys.modules.pop("petasos.scanners.prompt_guard", None)
        with (
            caplog.at_level(logging.DEBUG, logger="petasos.scanners"),
            patch("builtins.__import__", side_effect=selective_import),
        ):
            importlib.import_module("petasos.scanners")
        assert any("PromptGuardScanner not available" in r.message for r in caplog.records)

    def test_broken_presidio_reraises(self) -> None:
        original_import = __import__

        def selective_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if "presidio" in name and "scanners" in name:
                raise ImportError(name="not_a_backend_dep")
            return original_import(name, *args, **kwargs)

        sys.modules.pop("petasos.scanners", None)
        sys.modules.pop("petasos.scanners.presidio", None)
        with (
            patch("builtins.__import__", side_effect=selective_import),
            pytest.raises(ImportError) as exc_info,
        ):
            importlib.import_module("petasos.scanners")
        assert getattr(exc_info.value, "name", None) == "not_a_backend_dep"

    def test_missing_presidio_removes_both_from_all(self) -> None:
        original_import = __import__

        def selective_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if "presidio" in name and "scanners" in name:
                raise ImportError(name="presidio_analyzer")
            return original_import(name, *args, **kwargs)

        sys.modules.pop("petasos.scanners", None)
        sys.modules.pop("petasos.scanners.presidio", None)
        with patch("builtins.__import__", side_effect=selective_import):
            mod = importlib.import_module("petasos.scanners")
            assert "PresidioScanner" not in mod.__all__
            assert "anonymize" not in mod.__all__
            assert "MinimalScanner" in mod.__all__

    def test_minimal_always_present(self) -> None:
        mod = self._reload_scanners()
        assert "MinimalScanner" in mod.__all__


def test_prompt_guard_scanner_is_exported_on_a_base_install() -> None:
    import petasos.scanners as scanners_pkg

    # Parent bindings and sys.modules must identify the same restored package.
    assert scanners_pkg is sys.modules["petasos.scanners"]
    assert vars(scanners_pkg)["semgrep"] is sys.modules["petasos.scanners.semgrep"]
    assert "PromptGuardScanner" in scanners_pkg.__all__
    assert scanners_pkg.PromptGuardScanner().name == "prompt_guard"


def _advice(name: str) -> str:
    with pytest.raises(ImportError, match="was removed") as caught:
        exec(f"from petasos.scanners import {name}", {})
    return str(caught.value)


_REMOVED = (
    "LlamaFirewallScanner",
    "LlmGuardScanner",
    "ScannerBuildStatus",
    "ScannerOutcome",
    "build_scanners",
)


@pytest.mark.parametrize("name", _REMOVED)
def test_looking_for_a_removed_name_finds_nothing_and_does_not_fail(name: str) -> None:
    """Code asks this way whether a scanner is there."""
    import petasos.scanners as scanners

    fallback = object()
    assert not hasattr(scanners, name)
    assert getattr(scanners, name, fallback) is fallback
    with pytest.raises(AttributeError, match="was removed"):
        getattr(scanners, name)
    with pytest.raises(AttributeError, match="was removed"):
        exec(f"scanners.{name}", {"scanners": scanners})


@pytest.mark.parametrize("name", _REMOVED)
def test_the_advice_for_a_name_removed_since_0_5_names_things_that_import(name: str) -> None:
    named = re.search(r"Use (\w+)(?: and (\w+))? from (petasos[\w.]*\w)", _advice(name))
    assert named is not None
    module = importlib.import_module(named[3])
    for replacement in filter(None, (named[1], named[2])):
        assert hasattr(module, replacement)


async def test_the_advice_for_build_scanners_works_as_written() -> None:
    from petasos import Pipeline
    from petasos.config import PetasosConfig
    from petasos.scanners import registry

    call = re.search(r"compose\(.*?\)\)", _advice("build_scanners"))
    assert call is not None
    config = PetasosConfig()
    built = eval(call[0], {**vars(registry), "config": config})
    assert (await Pipeline(scanners=built.scanners, config=config).inspect("hello")).safe
    assert {status.id for status in built.statuses} == {"presidio", "prompt_guard", "semgrep"}


@pytest.mark.parametrize("name", ["LlamaFirewallScanner", "LlmGuardScanner"])
def test_the_advice_for_a_removed_scanner_leads_to_one_that_can_scan(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    from petasos.cli import main
    from petasos.scanners.registry import spec_for

    text = _advice(name)
    spec = spec_for("prompt_guard")
    assert spec is not None
    assert f"petasos[{spec.extra}]" in text
    command = re.search(r"petasos (scanner prepare \w+)", text)
    assert command is not None
    code = main(command[1].split())
    out = capsys.readouterr()
    # Without the packages or a token, the command says which is missing.
    assert code == 0 or "petasos[prompt-guard]" in out.out + out.err or "token" in out.out


def test_the_advice_for_the_status_types_matches_them() -> None:
    from petasos.scanners.registry import ScannerState, ScannerStatus

    fields = set(ScannerStatus.__dataclass_fields__)
    assert {"id", "label", "state"} <= fields
    assert not {"scanner_id", "display_name", "outcome"} & fields
    text = _advice("ScannerOutcome")
    assert all(state in text for state in get_args(ScannerState))


def test_any_other_missing_name_is_an_ordinary_missing_attribute() -> None:
    import petasos.scanners

    assert not hasattr(petasos.scanners, "NoSuchScanner")
