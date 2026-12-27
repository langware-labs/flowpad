"""The drivers Flowpad ships, by what their items are."""

from __future__ import annotations

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.driver_registry import SHIPPED_ROOT, driver_folders, load_module
from flow_sdk.sources.base import Family


def shipped(family: Family) -> list[str]:
    return [f.name for f in driver_folders(SHIPPED_ROOT) if DataDriver.loaded(f.name).family == family.value]


def double_of(name: str):
    """The driver's own ``Double`` (its ``tests/matrix.py``), entered by the caller."""
    return load_module(SHIPPED_ROOT / name / "tests", "matrix").Double()


def suite_cells(family: Family, cases, *, stress: bool) -> list:
    """``(name, case)`` for every shipped driver of ``family`` and the ``cases`` its capabilities choose."""
    import pytest  # noqa: PLC0415

    return [
        pytest.param(name, case, id=f"{name}-{case.name}")
        for name in shipped(family)
        for case in cases.chosen(DataDriver.loaded(name).cls.capabilities, stress=stress)
    ]
