"""Two accounts never mix in one channel: the first account a read names is the channel's, and a later
read signed in as another one is refused before anything it read is used (``reads_as`` / ``identify``)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.health import classify
from flow_sdk.sources import reads_as

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


async def test_the_first_account_is_adopted_and_another_is_refused(monkeypatch):
    stamped = []

    async def stamp(row, *, account_key, identities):
        stamped.append((account_key, identities))
        row.account_key, row.account_identities = account_key, identities

    monkeypatch.setattr("flow_sdk.ingest.driver_runtime.stamp_identity", stamp)
    row = SimpleNamespace(id="ds-1", account_key="", account_identities=[])
    driver = DataDriver.loaded("agent")

    await driver.identify(row)
    await reads_as("Dana Levi")
    assert stamped == [("Dana Levi", ["Dana Levi"])]

    await driver.identify(row)
    await reads_as("dana levi")  # the same account, as the page spells it
    with pytest.raises(Exception) as caught:
        await reads_as("Someone Else")
    assert classify(caught.value)[1] == "account_changed"
    assert len(stamped) == 1
