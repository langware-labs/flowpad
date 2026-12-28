"""Every shipped message channel, through the shared behavior suite (``flow_sdk.ingest.channel_suite``): the
cases its ``capabilities`` value selects, against its own ``Double``. Stress cases are the long tier."""

from __future__ import annotations

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.channel_suite import CASES, Subject, line
from flow_sdk.ingest.suite import connected
from flow_sdk.sources.base import Family
from flow_sdk.sources.capabilities import Calls
from flow_sdk.sources.testing.double import CallDouble, ChannelDouble
from tests.utils.shipped_drivers import double_of, shipped, suite_cells

pytestmark = [pytest.mark.timeout(60)]  # do not increase timeout without approval


@pytest.mark.parametrize("name", shipped(Family.MESSAGE))
def test_every_channel_ships_a_double_of_the_one_interface(name):
    double = double_of(name)
    calls = DataDriver.loaded(name).cls.capabilities.calls is not Calls.NONE
    interface = CallDouble if calls else ChannelDouble
    assert isinstance(double, interface), f"{name}: tests/matrix.py Double is not a {interface.__name__}"


async def _run_calls(name: str, case, monkeypatch) -> None:
    async with double_of(name) as double:
        monkeypatch.setattr(DataDriver.loaded(name), "credentials_for", double.credentials)
        async with line(double) as subject:
            await case.run(subject)


async def _run(name: str, case, monkeypatch) -> None:
    if DataDriver.loaded(name).cls.capabilities.calls is not Calls.NONE:
        return await _run_calls(name, case, monkeypatch)
    with double_of(name) as double:
        monkeypatch.setattr(DataDriver.loaded(name), "credentials_for", double.credentials)
        async with connected(double, Subject, allowed_senders=[double.sender]) as subject:
            await case.run(subject)


@pytest.mark.parametrize(("name", "case"), suite_cells(Family.MESSAGE, CASES, stress=False))
async def test_a_channel_behaves_as_its_capabilities_say(name, case, monkeypatch):
    await _run(name, case, monkeypatch)


@pytest.mark.long
@pytest.mark.parametrize(("name", "case"), suite_cells(Family.MESSAGE, CASES, stress=True))
async def test_a_channel_holds_under_stress(name, case, monkeypatch):
    await _run(name, case, monkeypatch)
