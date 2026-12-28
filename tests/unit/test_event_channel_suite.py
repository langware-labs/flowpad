"""Every shipped event channel (calendar), through the shared behavior suite (``flow_sdk.ingest.event_suite``): the
cases its ``capabilities`` value selects, against its own ``Double``. Stress cases are the long tier."""

from __future__ import annotations

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.event_suite import CASES, EventSubject
from flow_sdk.ingest.suite import connected
from flow_sdk.sources.base import Family
from flow_sdk.sources.testing.double import EventDouble
from tests.utils.shipped_drivers import double_of, shipped, suite_cells

pytestmark = [pytest.mark.timeout(60)]  # do not increase timeout without approval


@pytest.mark.parametrize("name", shipped(Family.CALENDAR))
def test_every_calendar_ships_a_double_of_the_one_interface(name):
    assert isinstance(double_of(name), EventDouble), f"{name}: tests/matrix.py Double is not an EventDouble"


async def _run(name: str, case, monkeypatch) -> None:
    with double_of(name) as double:
        monkeypatch.setattr(DataDriver.loaded(name), "credentials_for", double.credentials)
        async with connected(double, EventSubject) as subject:
            await case.run(subject)


@pytest.mark.parametrize(("name", "case"), suite_cells(Family.CALENDAR, CASES, stress=False))
async def test_a_calendar_behaves_as_its_capabilities_say(name, case, monkeypatch):
    await _run(name, case, monkeypatch)


@pytest.mark.long
@pytest.mark.parametrize(("name", "case"), suite_cells(Family.CALENDAR, CASES, stress=True))
async def test_a_calendar_holds_under_stress(name, case, monkeypatch):
    await _run(name, case, monkeypatch)
