"""Every shipped message channel, through the shared behavior suite (``flow_sdk.ingest.channel_suite``): the
cases its ``capabilities`` value selects, against its own ``Double``. Stress cases are the long tier."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import SourceStatus
from flow_sdk.ingest.channel_suite import CASES, Subject, line
from flow_sdk.ingest.driver_registry import SHIPPED_ROOT, load_module
from flow_sdk.ingest.sync import sync_source
from flow_sdk.ingest.testing import make_data_source
from flow_sdk.sources.base import Family
from flow_sdk.sources.capabilities import Calls
from flow_sdk.sources.testing.double import CallDouble, ChannelDouble

pytestmark = [pytest.mark.timeout(60)]  # do not increase timeout without approval


def _channels() -> list[str]:
    names = sorted(p.name for p in Path(SHIPPED_ROOT).iterdir() if (p / "data_driver.json").is_file())
    return [n for n in names if getattr(DataDriver.loaded(n).cls, "family", None) is Family.MESSAGE]


def _cells(stress: bool) -> list:
    return [
        pytest.param(name, case, id=f"{name}-{case.name}")
        for name in _channels()
        for case in CASES
        if case.stress == stress and case.applies(DataDriver.loaded(name).cls.capabilities)
    ]


@pytest.mark.parametrize("name", _channels())
def test_every_channel_ships_a_double_of_the_one_interface(name):
    double = load_module(SHIPPED_ROOT / name / "tests", "matrix").Double()
    calls = DataDriver.loaded(name).cls.capabilities.calls is not Calls.NONE
    interface = CallDouble if calls else ChannelDouble
    assert isinstance(double, interface), f"{name}: tests/matrix.py Double is not a {interface.__name__}"


async def _run_calls(name: str, case, monkeypatch) -> None:
    async with load_module(SHIPPED_ROOT / name / "tests", "matrix").Double() as double:
        monkeypatch.setattr(DataDriver.loaded(name), "credentials_for", double.credentials)
        async with line(double) as subject:
            await case.run(subject)


async def _run(name: str, case, monkeypatch) -> None:
    if DataDriver.loaded(name).cls.capabilities.calls is not Calls.NONE:
        return await _run_calls(name, case, monkeypatch)
    with load_module(SHIPPED_ROOT / name / "tests", "matrix").Double() as double:
        driver = DataDriver.loaded(name)
        monkeypatch.setattr(driver, "credentials_for", double.credentials)
        source = make_data_source(
            name, name=f"suite {name} {uuid.uuid4().hex[:6]}", config=dict(double.config),
            status=SourceStatus.ACTIVE.value, allowed_senders=[double.sender], **dict(double.fields),
        )
        await source.save()
        try:
            await sync_source(source)  # one empty pass: what is delivered next is new, not a backfill
            await case.run(Subject(source, double, driver.cls.capabilities))
        finally:
            await source.delete()


@pytest.mark.parametrize(("name", "case"), _cells(stress=False))
async def test_a_channel_behaves_as_its_capabilities_say(name, case, monkeypatch):
    await _run(name, case, monkeypatch)


@pytest.mark.long
@pytest.mark.parametrize(("name", "case"), _cells(stress=True))
async def test_a_channel_holds_under_stress(name, case, monkeypatch):
    await _run(name, case, monkeypatch)
