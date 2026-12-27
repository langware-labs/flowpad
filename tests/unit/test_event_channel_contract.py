"""The event channel contract (``docs/event_channels.md``): one base, one capabilities value with every field
stated, and a loader that refuses a calendar whose value and code disagree. As ``test_message_channel_contract``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.driver_registry import DriverLoadError, check_family
from flow_sdk.sources.base import Family
from flow_sdk.sources.capabilities import Arrival, EventCapabilitiesSpec, Link
from flow_sdk.sources.families import CalendarSource, EventChannel, capability_problems
from flow_sdk.sources.memory import MemoryStore
from flow_sdk.sources.testing.capabilities import no_capabilities, no_event_capabilities
from tests.utils.shipped_drivers import shipped


@pytest.mark.parametrize("name", shipped(Family.CALENDAR))
def test_every_shipped_calendar_declares_capabilities_its_code_agrees_with(name):
    driver = DataDriver.loaded(name)
    assert issubclass(driver.cls, EventChannel) and capability_problems(driver.cls) == []
    caps = driver.cls.capabilities
    assert (driver.own_events, driver.answers_entries) == (caps.own_events, caps.answers), "what the page reads"


def test_a_capabilities_value_has_no_defaults():
    stated = no_event_capabilities().model_dump()
    for field in EventCapabilitiesSpec.model_fields:
        with pytest.raises(ValidationError):
            EventCapabilitiesSpec(**{k: v for k, v in stated.items() if k != field})


def test_a_calendar_states_its_flags_only_in_its_capabilities_and_only_an_event_channels():
    with pytest.raises(TypeError, match="own_events"):

        class _Stray(CalendarSource):  # the name from before the contract
            own_events = True

    with pytest.raises(TypeError, match="EventCapabilitiesSpec"):

        class _AMessageChannels(EventChannel):
            capabilities = no_capabilities()


def test_the_loader_refuses_a_calendar_that_says_nothing_or_what_its_code_contradicts():
    class _Silent(EventChannel, MemoryStore):
        pass

    class _Claims(EventChannel, MemoryStore):
        capabilities = no_event_capabilities(arrival={Arrival.POLL}, answers=True, permalink=Link.FORMULA)

        async def verify(self):  # Verifiable, undeclared
            ...

    manifest = SimpleNamespace(name="test", reflect=["record"])
    with pytest.raises(DriverLoadError, match="_Silent declares no `capabilities` of its own"):
        check_family(_Silent, manifest)
    with pytest.raises(DriverLoadError) as refused:
        check_family(_Claims, manifest)
    assert str(refused.value).split("; ") == [
        "_Claims: `answers` is declared but EntryAnswering is missing",
        "_Claims: `verify` is not declared but Verifiable is present",
        "_Claims: `permalink` is formula, yet an entry carries its provider's own link or none",
    ]
