"""What stays in memory is not walked by every full garbage collection."""

from __future__ import annotations

import gc

import pytest

from flow_sdk.server import heap_freeze


@pytest.fixture()
def freezing():
    heap_freeze.start()
    yield
    heap_freeze.stop()
    gc.unfreeze()


def test_what_is_alive_is_frozen_once_full_passes_have_cost_the_budget(freezing, monkeypatch) -> None:
    before = gc.get_freeze_count()
    monkeypatch.setattr(heap_freeze, "BUDGET_S", 3600.0)
    gc.collect()
    assert gc.get_freeze_count() == before

    monkeypatch.setattr(heap_freeze, "BUDGET_S", 0.0)
    gc.collect(1)
    assert gc.get_freeze_count() == before
    gc.collect()
    assert gc.get_freeze_count() > before
    assert heap_freeze._spent == 0.0
