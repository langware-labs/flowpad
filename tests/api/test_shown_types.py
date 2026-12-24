"""A doc shown as "Statements": every list agrees on which docs those are, over HTTP."""

import pytest

import flow_sdk.models.entities  # noqa: F401
from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.schema_registry import SchemaRegistry

pytestmark = pytest.mark.asyncio

# No `tags:` header, as when the block is written by hand: its own tag is what binds the doc.
STATEMENTS = """# The zebrafish rules

```statements
tag: --shown--.rules
statements:
  - text: One.
    basis: stated
```
"""


async def _index(path, text: str) -> str:
    path.write_text(text)
    doc_id = mint_uuid()
    [record] = SchemaRegistry.get("markdown").from_disk_fn(FSRef(path), doc_id)
    await record.sync_to_db()
    return doc_id


async def test_lookup_search_and_graph_name_the_same_docs(bootstrapped_client, tmp_path):
    rules = await _index(tmp_path / "rules.md", STATEMENTS)
    notes = await _index(tmp_path / "notes.md", "# Notes on zebrafish\n")

    async def get(url: str) -> dict:
        resp = await bootstrapped_client.get(url)
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]

    shown = {row["id"]: row for row in (await get("/api/v1/assets/shown-types"))["shown"]}
    assert shown[rules] == {
        "id": rules,
        "type": "markdown",
        "path": str(tmp_path / "rules.md"),
        "shown_as": "statement_doc",
    }
    assert notes not in shown

    for query in ("", "q=zebrafish&"):  # browsing, and the full-text search

        async def found(params: str) -> dict[str, str | None]:
            rows = (await get(f"/api/v1/search?{query}{params}&limit=500"))["results"]
            return {r["record_id"]: r.get("shown_as") for r in rows if r["record_id"] in (rules, notes)}

        assert await found("record_type=statement_doc") == {rules: "statement_doc"}
        assert await found("record_type=markdown&shown=true") == {notes: None}
        # Every caller that asks for markdown keeps getting every doc.
        assert await found("record_type=markdown") == {rules: "statement_doc", notes: None}

    graph = await get("/api/v1/subgraph/tag?root=--shown--")
    [node] = [n for n in graph["nodes"] if n["id"] == rules]
    assert (node["type"], node["properties"]["shown_as"]) == ("markdown", "statement_doc")
    assert node["properties"]["statement_doc"]["heading"] == "The zebrafish rules"

    assert "--shown--.rules" in (await get("/api/v1/tags/names"))["names"]

    types = {t["type_name"]: t for t in (await get("/api/v1/assets/types"))["types"]}
    assert types["statement_doc"]["icon"] == "flowpad.statements"

    for q in ("", "q=zebrafish&"):  # a tag that is only on the block finds its doc
        rows = (await get(f"/api/v1/search?{q}record_type=markdown&tags=--shown--"))["results"]
        assert [r["record_id"] for r in rows] == [rules]
