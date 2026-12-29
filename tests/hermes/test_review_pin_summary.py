"""A pinned doctor's guardrail summary is printed once."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from petasos.hermes.doctor import examine, render_text
from petasos.hermes.pin_cmd import change_pin
from tests.hermes.conftest import healthy_home
from tests.hermes.test_pin import scope as scope
from tests.hermes.test_review_install_support import isolated_home as isolated_home

if TYPE_CHECKING:
    from types import SimpleNamespace


@pytest.mark.parametrize("verbose", [False, True])
@pytest.mark.parametrize("writable", [False, True])
def test_pinned_guardrail_summary_printed_once(
    scope: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, verbose: bool, writable: bool
) -> None:
    healthy_home(scope.home, monkeypatch)
    assert change_pin(scope.home, write=True)[1] == 0
    monkeypatch.setattr("petasos.hermes.doctor_pin.writable", lambda _: writable)
    monkeypatch.setattr("petasos.hermes.doctor_pin._file_writable", lambda _: writable)
    report = examine(scope.home, home_reason="test")
    pin = next(check for check in report.checks if check.id == "pin")
    text = render_text(report, verbose=verbose, color=False)
    # A warned pin is a step as well as a line of the full report.
    assert text.count(pin.summary) == (2 if verbose and pin.status == "warn" else 1)
    assert text.count(report.paths_summary) == int(verbose)
    if verbose:
        assert "Paths protected today:" in text
