from __future__ import annotations

import pytest

from flow_sdk import wiki as wiki_links
from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.claude_memory_entities import Docs
from flow_sdk.builtin.skill import Skill
from flow_sdk.builtin.wiki import Wiki, WikiEntry
from flow_sdk.fs_store.operations import namespace_roots
from flow_sdk.wiki.parser import canonicalize_word
from flow_sdk.wiki.run_scope import link_scope
from flow_sdk.wiki.service import (
    bind,
    default_wiki_id,
    ensure_default_wiki,
    resolve,
    unbind,
)
from tests.wiki._seed import seed_doc, seed_wiki_project

pytestmark = pytest.mark.asyncio








async def test_project_save_creates_one_stable_default_wiki(records_root, tmp_path):
    project = await seed_wiki_project(tmp_path)
    first = await ensure_default_wiki(project)
    second = await ensure_default_wiki(project)

    assert first.id == default_wiki_id(str(project.id))
    assert second.id == first.id
    assert first.uname == f"wiki-{project.id}"
    assert first.project_id == str(project.id)
    children = [getattr(child, "value", child) for child in await project.get_children()]
    assert [child.id for child in children].count(first.id) == 1
    assert await first.get_record() is None


async def test_bind_is_stable_and_unbind_is_idempotent(records_root, tmp_path):
    project = await seed_wiki_project(tmp_path)
    wiki = await ensure_default_wiki(project)
    doc = await seed_doc(project, tmp_path, "Bound")

    first = await bind(wiki, "./Bound.md#Heading|Alias", doc.typeid)
    second = await bind(wiki, "Bound", doc.typeid)
    assert first.id == second.id
    assert first.word == "Bound"
    assert isinstance(second, WikiEntry)

    assert await unbind(wiki, "Bound") is True
    assert await unbind(wiki, "Bound") is True
    assert (await resolve(wiki, "Bound"))["kind"] == "resolved"  # implicit again


async def test_explicit_entry_wins_and_dangling_entry_blocks_fallback(records_root, tmp_path):
    project = await seed_wiki_project(tmp_path)
    wiki = await ensure_default_wiki(project)
    implicit = await seed_doc(project, tmp_path, "Guide")
    explicit = await seed_doc(project, tmp_path, "Other")

    await bind(wiki, "Guide", explicit.typeid)
    result = await resolve(wiki, "Guide")
    assert result == {
        "kind": "resolved",
        "target_typeid": str(explicit.typeid),
        "source": "entry",
    }

    await explicit.delete()
    assert await resolve(wiki, "Guide") == {"kind": "missing"}
    assert await Docs.get_by_id(implicit.id) is not None


async def test_implicit_missing_unique_and_ambiguous(records_root, tmp_path):
    project = await seed_wiki_project(tmp_path)
    wiki = await ensure_default_wiki(project)
    doc = await seed_doc(project, tmp_path, "Setup")

    assert await resolve(wiki, "Missing") == {"kind": "missing"}
    assert await resolve(wiki, "Setup") == {
        "kind": "resolved",
        "target_typeid": str(doc.typeid),
        "source": "implicit",
    }

    folder = tmp_path / "skill"
    folder.mkdir()
    skill = Skill(
        id=mint_uuid(),
        name="Setup",
        uname="Setup",
        asset_ref=str(folder),
        project_id=str(project.id),
    )
    await skill.save()
    assert await resolve(wiki, "Setup") == {"kind": "ambiguous"}


async def test_named_wiki_has_no_implicit_fallback(records_root, tmp_path):
    project = await seed_wiki_project(tmp_path)
    await seed_doc(project, tmp_path, "OnlyDefault")
    named = Wiki(
        id=mint_uuid(),
        uname=f"wiki-{mint_uuid()}",
        name="Curated",
        project_id=str(project.id),
        parent_type_id=str(project.typeid),
    )
    await project.add_child(named)
    assert await resolve(named, "OnlyDefault") == {"kind": "missing"}


async def test_a_namespaced_word_names_another_projects_page(records_root, tmp_path):
    ns = "other_" + mint_uuid().replace("-", "")
    here, there = tmp_path / "here", tmp_path / "there"
    here.mkdir()
    there.mkdir()
    mine, other = await seed_wiki_project(here), await seed_wiki_project(there, "Other Project")
    namespace_roots.remember(ns, there)
    own_page = await seed_doc(mine, here, "Setup")
    their_page = await seed_doc(other, there, "Setup", uname="Setup-2")
    source = await seed_doc(mine, here, "Source")
    body = f"[[Setup]] [[--{ns}--.Setup|Their setup]] [[--{ns}--.Gone]] [[--nobody--.Setup]]"

    async def targets():
        await wiki_links.index("markdown", source.id, body)
        return {link.raw: link.target_id for link in await wiki_links.outgoing("markdown", source.id)}

    expected = {
        "Setup": own_page.id,
        f"--{ns}--.Setup|Their setup": their_page.id,
        f"--{ns}--.Gone": None,
        "--nobody--.Setup": None,
    }
    assert await targets() == expected
    async with link_scope():  # an index run answers the same from memory
        assert await targets() == expected
    assert [link.src_id for link in await wiki_links.backlinks("markdown", their_page.id)] == [source.id]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" Word ", "Word"),
        ("Word|Alias", "Word"),
        ("Word#Heading", "Word"),
        ("Word^block", "Word"),
        ("./Word.md", "Word"),
        ("Folder/child.md", "Folder"),
    ],
)
async def test_word_normalization_preserves_existing_behavior(raw, expected):
    assert canonicalize_word(raw) == expected
