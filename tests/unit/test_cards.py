"""Cards: typed ``card`` blocks in markdown docs, and the tree of index tables over them (`flow_sdk/cards`)."""

import json
from pathlib import Path

import pytest

from flow_sdk.cards.blocks import drop_card, parse_cards, put_card
from flow_sdk.cards.table import read_table, split_row
from flow_sdk.cards.tree import walk
from flow_sdk.lw import collection as lw

TAPO = """# Tapo

```card
id: tapo
kind: brand
status: route  # through SmartThings
route: ../providers/st.md
```

Text between cards stays.

```card
id: p110
kind: brand
status: soon
```
"""


@pytest.fixture
def project(tmp_path: Path, request) -> Path:
    (tmp_path / "flow.json").write_text('{"name": "cards-test"}')
    schema = tmp_path / "agentic-assets" / "data_schema" / "brand"
    schema.mkdir(parents=True)
    (schema / "data_schema.json").write_text(json.dumps({
        "type": "data_schema", "name": "brand", "ns": "cardstest" + request.node.name.replace("_", "")[4:24],
        "fields": {"status": {"shape": "enum:supported|route|soon"}, "route": {"shape": "?string"}},
    }))
    (schema / "description.md").write_text("A brand.")
    dev = tmp_path / "devices"
    (dev / "brands").mkdir(parents=True)
    (dev / "providers").mkdir()
    (dev / "index.md").write_text("| Table |\n|---|\n| [Brands](brands/index.md) |\n| [Providers](providers/index.md) |\n")
    (dev / "brands" / "index.md").write_text("| Brand | Status |\n|---|---|\n| [Tapo](tapo.md) | route |\n| Hager | soon |\n")
    (dev / "providers" / "index.md").write_text("| Provider |\n|---|\n| [ST](st.md) |\n")
    (dev / "providers" / "st.md").write_text("# SmartThings\n")
    (dev / "brands" / "tapo.md").write_text(TAPO)
    return tmp_path


def test_cards_parse_and_check_against_their_kind(project):
    doc = project / "devices/brands/tapo.md"
    cards = parse_cards(doc.read_text(), doc, project)
    assert [(c.id, c.kind, c.data["status"], c.problems) for c in cards] == [
        ("tapo", "brand", "route", []), ("p110", "brand", "soon", [])]
    bad = parse_cards("```card\nid: x\nkind: brand\nstatus: maybe\nextra: 1\n```\n```card\nid: x\nkind: nope\n```\n", doc, project)
    assert any("status" in p for p in bad[0].problems) and any("extra: unknown field" in p for p in bad[0].problems)
    assert "no kind 'nope'" in bad[1].problems[0] and any("used by another card" in p for p in bad[1].problems)


def test_put_replaces_one_card_and_leaves_the_rest_byte_for_byte(project):
    doc = project / "devices/brands/tapo.md"
    assert put_card(doc, "p110", "brand", {"status": "supported"}, project) == []
    text = doc.read_text()
    assert text.split("```card\nid: p110")[0] == TAPO.split("```card\nid: p110")[0]  # comment kept
    assert "status: supported" in text
    assert put_card(doc, "p110", "brand", {"status": "maybe"}, project) and "status: supported" in doc.read_text()
    assert drop_card(doc, "p110") == [] and "p110" not in doc.read_text() and "Text between cards stays." in doc.read_text()


def test_table_is_read_strictly():
    assert split_row(r"| [A](a.md) | x \| y |") == ["[A](a.md)", "x | y"]
    # What the doc editor writes when it saves a table: padding, escapes, `<br />` for an empty cell.
    assert split_row(r"| Hager                     | not\_supported | <br />      |") == ["Hager", "not_supported", ""]
    table = read_table("# T\n\n| a | b |\n|:--|--:|\n| [A](a.md) | 1 |\n| 2 |\n\n| c |\n|---|\n")
    assert table.header == ["a", "b"] and table.rows[0].link == ("A", "a.md") and table.rows[0].line == 5
    assert [m for _, m in table.problems] == ["1 cells; the header has 2", "a second table; an index holds exactly one"]


def test_tree_walks_once_and_reports_what_is_off(project):
    dev = project / "devices"
    tree = walk(dev / "index.md", project)
    assert tree.problems == []
    assert {p.name for p in tree.nodes} == {"index.md", "tapo.md", "st.md"}
    assert tree.backlinks[(dev / "providers/st.md").resolve()] == [(dev / "providers/index.md").resolve(), (dev / "brands/tapo.md").resolve()]
    (dev / "brands" / "orphan.md").write_text("x")
    (dev / "brands" / "index.md").write_text("| Brand |\n|---|\n| [Tapo](tapo.md) |\n| [Gone](gone.md) |\n| [Again](../providers/st.md) |\n")
    found = [p.message for p in walk(dev / "index.md", project).problems]
    assert any("gone.md, which does not exist" in m for m in found)
    assert any("reached twice" in m for m in found)
    assert any("not reached from the root" in m for m in found)


def test_statements_ignore_cards(project):
    doc = project / "docs" / "arch.md"
    doc.parent.mkdir()
    doc.write_text("```statements\ntag: a.b\nstatements:\n  - text: One.\n```\n\n" + TAPO)
    collection = lw.load(doc.parent)
    assert [b.kind for b in collection.blocks] == ["statements"] and lw.check(collection) == []
