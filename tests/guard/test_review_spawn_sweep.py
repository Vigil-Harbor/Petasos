"""Spawn sweeps preserve live reservations despite timestamp ordering."""

from petasos.guard.fanout import SpawnBudget


def test_sweep_keeps_live_out_of_order_reservations() -> None:
    budget = SpawnBudget(100.0)
    assert budget.try_consume("first", cap=2, now=15.0)
    assert budget.try_consume("first", cap=2, now=10.0)
    assert budget.try_consume("other", cap=1, now=111.0)
    assert not budget.try_consume("first", cap=1, now=112.0)
    assert budget.try_consume("first", cap=1, now=115.0)


def test_sweep_releases_stale_reservations() -> None:
    budget = SpawnBudget(100.0)
    assert budget.try_consume("first", cap=1, now=10.0)
    assert budget.try_consume("other", cap=1, now=111.0)
    assert budget.try_consume("first", cap=1, now=112.0)


def test_session_releases_out_of_order_expiry_between_sweeps() -> None:
    budget = SpawnBudget(100.0)
    assert budget.try_consume("first", cap=2, now=100.0)
    assert budget.try_consume("first", cap=2, now=95.0)
    assert budget.try_consume("other", cap=1, now=196.0)
    assert budget.try_consume("first", cap=2, now=196.0)
    assert not budget.try_consume("first", cap=2, now=197.0)
