"""A markdown doc with ``statements`` blocks is SHOWN as "Statements" and stays a ``markdown`` row.

The row keeps what its blocks say (``statement_doc``), derived from the text; ``TypeInfo.view_of`` turns that
into the shown type, in Python and in SQL alike.
"""

import json
import sqlite3
from pathlib import Path

import pytest

import flow_sdk.models.entities  # noqa: F401 — the markdown row materializes as its own class
from flow_sdk.assets.types.markdown import statement_doc_of
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.migrations.migration_2026_12_statement_docs import lift
from flow_sdk.schema.type_info import register_all

register_all()

BLOCK = "```statements\ntag: --sd--.{tag}\nstatements:\n{rows}```\n"


def _block(tag: str, *basis: str) -> str:
    rows = "".join(f"  - text: S{i}.\n" + (f"    basis: {b}\n" if b else "") for i, b in enumerate(basis))
    return BLOCK.format(tag=tag, rows=rows)


def test_the_row_keeps_each_block_with_its_statements_by_basis():
    doc = statement_doc_of(
        f"# The rules #\n\n{_block('a', 'stated', 'proposed', '')}\n{_block('b', 'proven')}", Path("x.md")
    )
    assert doc["heading"] == "The rules"
    assert [b["tag"] for b in doc["blocks"]] == ["--sd--.a", "--sd--.b"]
    assert {k: v for k, v in doc["blocks"][0].items() if v} == {
        "tag": "--sd--.a",
        "stated": 1,
        "proposed": 1,
        "unmarked": 1,
    }


def test_a_title_with_links_is_kept_as_words():
    title = "# How [[data_mgmt.records]] follow [[The plan v1.2]] and [[crm.lead|a lead]]"
    heading = statement_doc_of(f"{title}\n\n{_block('a', 'stated')}", Path("x.md"))["heading"]
    assert heading == "How records follow The plan v1.2 and a lead"


@pytest.mark.parametrize(
    "text, blocks",
    [
        ("# Notes\n\nThese statements are prose.\n", 0),
        (f"````markdown\n{_block('a', 'stated')}````\n", 0),  # shown as an example inside another fence
        ("```statements\ntag: [\n```\n", 1),  # broken while it is being typed: still a statements doc
        ("```statements\ntag: --sd--.a\nstatements:\n  - text: 2026-99-99\n```\n", 1),  # YAML it cannot build
    ],
)
def test_what_makes_a_statements_doc(text, blocks):
    assert len(statement_doc_of(text, Path("x.md"))["blocks"]) == blocks


async def _index(path: Path, doc_id: str):
    from flow_sdk.core.entity.entity_model import Entity

    [record] = SchemaRegistry.get("markdown").from_disk_fn(FSRef(path), doc_id)
    return await Entity.from_record(record)


@pytest.mark.asyncio
async def test_the_shown_type_follows_the_text_and_is_counted_once(tmp_path):
    from flow_sdk.api.api_types.api_field import is_portable
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.db import get_db_driver

    driver, path, doc_id = get_db_driver(), tmp_path / "rules.md", mint_uuid()

    async def shown() -> tuple[int, int, list[str]]:
        counts = await driver.count_entities_grouped_by_type(shown=True)
        rows = [r["shown_as"] for r in await driver.list_shown_types() if r["path"] == str(path)]
        return counts.get("markdown", 0), counts.get("statement_doc", 0), rows

    path.write_text("# Rules\n")
    entity = await _index(path, doc_id)
    docs, statements, rows = await shown()
    assert rows == []

    path.write_text(f"# Rules\n\n{_block('a', 'stated')}")
    entity = await _index(path, doc_id)
    assert entity.type == "markdown" and SchemaRegistry.shown_type(entity.type, entity) == "statement_doc"
    assert await shown() == (docs - 1, statements + 1, ["statement_doc"])
    # Stored types are untouched, and what this machine derived never travels.
    assert (await driver.count_entities_grouped_by_type()).get("statement_doc") is None
    assert not is_portable(type(entity).model_fields["statement_doc"])

    path.write_text("# Rules\n\nThe last block was removed.\n")
    await _index(path, doc_id)
    assert await shown() == (docs, statements, [])


@pytest.mark.asyncio
async def test_docs_indexed_before_the_field_are_marked_once(tmp_path):
    db = tmp_path / "f.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE entities (id TEXT, type TEXT, data TEXT)")
    conn.execute("CREATE VIRTUAL TABLE entities_fts USING fts5(entity_id, type, content, tokenize='porter unicode61')")
    rows = {
        "old": ("markdown", {"title": "keep"}, f"# Old\n\n{_block('a', 'stated')}"),
        "prose": ("markdown", {}, "Some statements in prose."),
        "none": ("markdown", {}, "Nothing here."),
        "skill": ("skill", {}, _block("a", "stated")),
    }
    for rid, (type_name, data, text) in rows.items():
        conn.execute("INSERT INTO entities VALUES (?, ?, ?)", (rid, type_name, json.dumps(data)))
        conn.execute("INSERT INTO entities_fts VALUES (?, ?, ?)", (rid, type_name, text))
    conn.commit()

    assert (await lift(dry_run=True, db_path=str(db))).moved == ["old"]
    report = await lift(dry_run=False, db_path=str(db))
    assert (report.moved, report.failed) == (["old"], [])
    data = {rid: json.loads(raw) for rid, raw in conn.execute("SELECT id, data FROM entities")}
    assert data["old"]["title"] == "keep" and data["old"]["statement_doc"]["blocks"][0]["tag"] == "--sd--.a"
    assert data["prose"]["statement_doc"]["blocks"] == []
    assert data["none"] == {} and data["skill"] == {}
    assert conn.execute("SELECT count(*) FROM entities WHERE data LIKE '%statement_doc%'").fetchone() == (2,)
    assert (await lift(dry_run=False, db_path=str(db))).moved == []


@pytest.mark.asyncio
async def test_a_projects_blocks_with_the_links_that_lead_nowhere(tmp_path):
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.tags.bindings import project_blocks

    project, other = mint_uuid(), mint_uuid()

    async def write(name: str, text: str, owner: str = project) -> Path:
        path = tmp_path / name
        path.write_text(text)
        entity = await _index(path, mint_uuid())
        entity.project_id = owner
        await entity.save()
        return path

    def linked(tag: str, *deps: str) -> str:
        depends = "depends_on:\n" + "".join(f"  - {dep}\n" for dep in deps)
        return _block(tag, "stated").replace("statements:\n", f"{depends}statements:\n", 1)

    await write("base.md", f"# Base\n\n{_block('truth', 'stated')}\n```statements\ntag: [\n```\n")
    await write("own.md", "---\ntags: [--sd--.doc]\n---\n# A doc with a tag of its own\n")
    await write("elsewhere.md", f"# Elsewhere\n\n{_block('elsewhere', 'stated')}", other)
    gone = await write("gone.md", f"# Gone\n\n{_block('gone', 'stated')}")
    assets = await write(
        "assets.md",
        "# Assets\n\n" + linked("assets", "--sd--.truth", "--sd--.doc", "--sd--.elsewhere", "--sd--.gone").replace("--sd--", "sd"),
    )
    gone.unlink()

    blocks, missing = await project_blocks(project)
    # Not the broken one, the other project's, or the deleted doc's.
    assert {p.block.tag: p.doc_title for p in blocks} == {"--sd--.truth": "Base", "sd.assets": "Assets"}
    assert missing == ["sd.doc", "sd.elsewhere", "sd.gone", "sd.truth"]

    # The file is what is read: a link repaired there counts before the doc is indexed again. Another project's tag is
    # never called missing; a doc's own tag is a place to link to.
    assets.write_text("# Assets\n\n" + linked("assets", "--other--.x", "--sd--.doc").replace("tag: --sd--", "tag: sd"))
    blocks, missing = await project_blocks(project)
    assert [p.block.depends_on for p in blocks if p.block.tag == "sd.assets"] == [["--other--.x", "--sd--.doc"]]
    assert missing == []
