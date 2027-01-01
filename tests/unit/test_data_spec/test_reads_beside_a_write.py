"""Rows are read while rows are written: a write of one dataset never holds up a read of another, and a
read never sees a write halfway -- in its own dataset or in one its links lead into (``datasets.gate``)."""

from __future__ import annotations

import asyncio
import threading
import uuid

import pytest

from tests.unit.test_data_spec import test_row_links

crm = test_row_links.crm   # two datasets side by side: a lead links to a company

pytestmark = pytest.mark.timeout(5)


async def test_a_write_that_takes_long_does_not_hold_up_a_read_of_another_dataset(crm):
    from flow_sdk.builtin.dataset import Dataset
    from flow_sdk.instances.atomic import locked
    from tests.unit._graph_client import call_local

    root, companies, leads = crm
    other = Dataset(id=str(uuid.uuid4()), name="served", asset_ref=str(root / "agentic-assets/dataset/served"),
                    data_layout="io_folder", spec=leads.spec)
    await other.save()                                          # one the API can be asked for
    await other.put("dana", {"input": {"name": "Dana", "past": [], "notes": []}})
    with locked(root / ".flow" / "dataset-rows.lock"):          # the write waits here for as long as we like
        write = asyncio.create_task(companies.put("acme", {"input": {"name": "Acme"}}))
        got = (await call_local("GET", f"dataset/{other.id}/rows")).json()["data"]
        assert [r["key"] for r in got["rows"]] == ["dana"] and not write.done()
    await write
    assert companies.row("acme")["input"]["name"] == "Acme"
    go_on = threading.Event()                                   # nor does a read hold up the answer of a write
    read = asyncio.create_task(other._in_read_lane(go_on.wait))
    try:
        await asyncio.sleep(0)
        assert (await other.refresh_counts()).num_rows == 1 and not read.done()
    finally:
        go_on.set()
    await read


async def test_a_write_changes_nothing_under_a_read_that_looks_at_it(crm):
    from flow_sdk.datasets import gate

    _, companies, leads = crm
    await companies.put("acme", {"input": {"name": "Acme"}})
    acme = companies.ref_of(companies.row("acme")["id"])
    await leads.put("dana", {"input": {"name": "Dana", "company": acme, "past": [], "notes": []}})
    opened, go_on = threading.Event(), threading.Event()

    def read() -> tuple:
        rows, problems = leads.rows_and_problems()              # its link leads into the companies
        opened.set()
        go_on.wait()
        return len(rows), problems, companies.row("acme")["input"]["name"]

    reading = asyncio.create_task(leads._in_read_lane(read))
    try:
        await asyncio.to_thread(opened.wait)
        same = await companies.sync([{"key": "acme", "input": {"name": "Acme"}}])
        assert same["unchanged"] == ["acme"]                   # nothing to change: it waits for no read
        write = asyncio.create_task(companies.put("acme", {"input": {"name": "Acme Inc"}}))
        while not gate._landing:                                # checked, and at the point of changing the row
            await asyncio.sleep(0)
        assert not write.done()
    finally:
        go_on.set()
    assert await reading == (1, [], "Acme")
    await write
    assert companies.row("acme")["input"]["name"] == "Acme Inc"
