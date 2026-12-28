"""A read reuses the rows whose files did not change (``datasets.kept_rows``): what it opens, and that no change
is missed. On the same real project tree as ``test_row_links``."""

from __future__ import annotations

import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor

import pytest

from flow_sdk.datasets import kept_rows
from tests.unit.test_data_spec import test_row_links

crm = test_row_links.crm

pytestmark = pytest.mark.timeout(5)


async def test_a_read_opens_only_what_changed_and_misses_no_change(crm, monkeypatch):
    from flow_sdk.schema.data_spec.declared import load_root
    from flow_sdk.schema.data_spec.layout import FolderLayout

    root, companies, leads = crm
    monkeypatch.setattr(kept_rows, "COARSE_NS", 0)   # the rows here are written just now, so they would not be kept yet
    acme, _ = await companies.append([{"key": k, "input": {"name": k.title()}} for k in ("acme", "bolt")])
    await leads.append([{"key": k, "input": {"name": k.title(), "company": companies.ref_of(acme), "past": [], "notes": []}}
                        for k in ("dana", "eli", "fay")])
    opened, parse = [], FolderLayout.read_typed
    monkeypatch.setattr(FolderLayout, "read_typed", lambda self, at, *a, **k: opened.append(at.name) or parse(self, at, *a, **k))

    def read() -> tuple[dict, list[str]]:
        opened.clear()
        found = leads.query(order_by={"key": "asc"})
        return {r["key"]: r["input"]["name"] for r in found["rows"]}, opened[:]

    names = {"dana": "Dana", "eli": "Eli", "fay": "Fay"}
    assert read() == (names, ["dana", "eli", "fay"])
    leads.query()["rows"][0]["input"]["name"] = "changed by whoever asked"
    assert read() == (names, [])
    with ThreadPoolExecutor() as pool:   # the server reads in several threads, and each may build its own row type
        assert pool.submit(read).result() == (names, [])

    # an edit outside Flowpad that keeps the file's size and puts its time back
    lead = test_row_links._rows(root, "leads") / "dana/input/lead.json"
    before = lead.stat()
    lead.write_text(lead.read_text().replace("Dana", "Dora"))
    os.utime(lead, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert lead.stat().st_size == before.st_size
    assert read() == ({**names, "dana": "Dora"}, ["dana"])

    leads.rename_row("eli", "gil")
    leads.delete_row("fay")
    assert read() == ({"dana": "Dora", "gil": "Eli"}, ["gil"])

    # the row they link to goes: nothing of theirs is opened again, and both are problems now
    shutil.rmtree(test_row_links._rows(root, "companies") / "acme")
    assert read() == ({}, [])
    assert {p["key"] for p in leads.query()["problems"]} == {"dana", "gil"}

    # the schema changes: every row is read again, as the new one
    schema = root / "agentic-assets/data_schema/crm.lead/data_schema.json"
    fields = json.loads(schema.read_text())
    fields["fields"]["phone"] = {"shape": "string", "description": "Now required."}
    schema.write_text(json.dumps(fields))
    load_root(root)
    opened.clear()
    assert {p["errors"][0] for p in leads.query()["problems"]} == {"input.phone: Field required"}
    assert opened == ["dana", "gil"]
