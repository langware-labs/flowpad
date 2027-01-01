"""vfs-path → entity-typeid resolution (the map the asset URLs rely on).

Proves the core mapping `Entity.get_by_asset_ref(path) -> entity`: create a real
skill / agent on disk in an arbitrary path, run the real indexer, and confirm the
stored ``asset_ref`` resolves back to the SAME entity (correct type + id + scope)
— for both user-space and project-space.

Granularity matters and is asserted explicitly:
  * SKILL is folder-layout → its ``asset_ref`` is the FOLDER. The folder path
    resolves; the inner ``SKILL.md`` does NOT (exact-match only — no descendant
    ownership lookup). This is the gap a typeid/vfs deep-link to an inner file hits.
  * AGENT is file-layout → its ``asset_ref`` IS the ``.md`` file, so the file path
    (root == underlying file) resolves.

No mocks: real files, real indexer (`FSIndexer.index`), real SQLite via the
session DB fixture.
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.db import get_db_driver
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer import FSIndexer, IndexerOptions
from flow_sdk.fs_store.indexer.walkers.generic import walker_for
from flow_sdk.fs_store.record_types import RecordType

pytestmark = pytest.mark.asyncio

PROJECT_ID = "65daac3b-f3e4-5b1a-af77-6d1451ec5bc4"
#: The exact-path SELECT, then the containing-folder one.
EXACT_THEN_CONTAINING = 2


def _v5(name: str) -> str:
    """A valid v5 entity id (so it is adopted from frontmatter, not re-minted)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def _write_skill(root: Path, name: str, sid: str) -> Path:
    """Folder-layout skill: `<root>/.claude/skills/<name>/SKILL.md`. Returns the folder."""
    folder = root / ".claude" / "skills" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nid: {sid}\nname: {name}\ndescription: a test skill\n---\n\n# {name}\n",
        encoding="utf-8",
    )
    return folder


def _write_agent(root: Path, name: str, aid: str) -> Path:
    """File-layout agent: `<root>/.claude/agents/<name>.md`. Returns the file."""
    agents = root / ".claude" / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    md = agents / f"{name}.md"
    md.write_text(
        f"---\nid: {aid}\nname: {name}\ndescription: a test agent\n---\n\n# {name}\n",
        encoding="utf-8",
    )
    return md


async def _index(root: Path, scope: str, project_id: str | None = None):
    """Index skills+agents under `root`, with the given scope stamped on the root."""
    drv = get_db_driver()
    await drv.delete_entities_by_type(str(RecordType.SKILL))
    await drv.delete_entities_by_type(str(RecordType.SUBAGENT))
    idx = FSIndexer()
    idx.add_root(FSRef(root, record_type=RecordType.USER_HOME_FOLDER, scope=scope, project_id=project_id))
    idx.add_function(RecordType.USER_HOME_FOLDER, walker_for("skill"), RecordType.SKILL)
    idx.add_function(RecordType.USER_HOME_FOLDER, walker_for("subagent"), RecordType.SUBAGENT)
    return await idx.index(IndexerOptions(verbose=False, types=[RecordType.SKILL, RecordType.SUBAGENT]))


@pytest.mark.parametrize("scope,pid", [("user", None), ("project", PROJECT_ID)])
async def test_skill_folder_path_resolves_to_typeid(tmp_path: Path, initialize_test_db, scope, pid):
    sid = _v5(f"skill:{scope}:demo")
    folder = _write_skill(tmp_path, "demo_skill", sid)

    res = await _index(tmp_path, scope, pid)
    assert res.per_type[RecordType.SKILL].indexed == 1

    e = await Entity.get_by_asset_ref(str(folder.resolve()))
    assert e is not None, "skill folder path did not map to any entity"
    assert e.get_type() == str(RecordType.SKILL)
    assert e.id == sid
    assert e.scope == scope
    if pid:
        assert e.project_id == pid


@pytest.mark.parametrize("scope,pid", [("user", None), ("project", PROJECT_ID)])
async def test_agent_file_path_resolves_to_typeid(tmp_path: Path, initialize_test_db, scope, pid):
    aid = _v5(f"agent:{scope}:demo")
    md = _write_agent(tmp_path, "demo_agent", aid)

    res = await _index(tmp_path, scope, pid)
    assert res.per_type[RecordType.SUBAGENT].indexed == 1

    e = await Entity.get_by_asset_ref(str(md.resolve()))
    assert e is not None, "agent file path did not map to any entity"
    assert e.get_type() == str(RecordType.SUBAGENT)
    assert e.id == aid
    assert e.scope == scope
    if pid:
        assert e.project_id == pid


async def test_skill_inner_file_maps_to_owning_skill(tmp_path: Path, initialize_test_db):
    """The skill's `asset_ref` is the FOLDER; its inner `SKILL.md` maps to it.

    This is exactly the editor deep-link case: with ``resolve_containing=True``
    (the ``/assets/entity`` route's mode) `get_by_asset_ref` is exact-match
    first, then falls back to the deepest folder-layout ancestor
    (containing-folder ownership), so a file inside the skill folder resolves
    to the owning Skill entity. The default stays strict exact-match.
    """
    sid = _v5("skill:user:inner")
    folder = _write_skill(tmp_path, "inner_skill", sid)
    await _index(tmp_path, "user")

    # The folder (the canonical asset_ref) resolves...
    assert (await Entity.get_by_asset_ref(str(folder.resolve()))) is not None
    # ...and the underlying SKILL.md resolves to the owning skill via the
    # opt-in containing-folder fallback.
    inner = folder / "SKILL.md"
    e = await Entity.get_by_asset_ref(str(inner.resolve()), resolve_containing=True)
    assert e is not None, "inner SKILL.md did not map to the owning skill"
    assert e.get_type() == str(RecordType.SKILL)
    assert e.id == sid
    # The default keeps the strict exact-match contract for existing callers.
    assert (await Entity.get_by_asset_ref(str(inner.resolve()))) is None


async def test_get_by_asset_ref_uses_single_multi_type_query(tmp_path: Path, initialize_test_db):
    """Asset-ref resolution must run as a single multi-type SELECT, not one query per type."""
    from sqlalchemy import event

    sid = _v5("skill:user:single-query")
    folder = _write_skill(tmp_path, "single_query_skill", sid)
    await _index(tmp_path, "user")

    drv = get_db_driver()
    selects: list[str] = []

    def _count_selects(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    event.listen(drv.engine.sync_engine, "before_cursor_execute", _count_selects)
    try:
        selects.clear()
        hit = await Entity.get_by_asset_ref(str(folder.resolve()), resolve_containing=True)
        assert hit is not None and hit.id == sid
        assert len(selects) == 1, f"exact hit should run 1 SELECT, got {len(selects)}"

        selects.clear()
        inner_hit = await Entity.get_by_asset_ref(str((folder / "SKILL.md").resolve()), resolve_containing=True)
        assert inner_hit is not None and inner_hit.id == sid
        assert len(selects) == EXACT_THEN_CONTAINING, f"containing-folder hit should run 2 SELECTs, got {len(selects)}"

        selects.clear()
        missing = tmp_path / "does_not_exist" / "deep" / "file.txt"
        assert await Entity.get_by_asset_ref(str(missing), resolve_containing=True) is None
        assert len(selects) == EXACT_THEN_CONTAINING, f"miss with resolve_containing=True should run 2 SELECTs, got {len(selects)}"

        selects.clear()
        assert await Entity.first_across_asset_owners("asset_ref", []) is None
        assert len(selects) == 0
    finally:
        event.remove(drv.engine.sync_engine, "before_cursor_execute", _count_selects)

