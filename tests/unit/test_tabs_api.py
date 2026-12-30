"""Terminal tab backend contract (post Tab-entity cutover).

The strip lists terminals from the `Tab` entity (frontend query); the backend
keeps only `tabs/close` (batched PTY/worker teardown). Membership flags
(`tabbed`, the AP `visible` alias) are deleted — membership IS a `Tab` row
(see tests/unit/test_tab_entity.py).

Entity-level direct calls (no HTTP).
"""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.claude_memory_entities import Docs
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.shell import Shell
from flow_sdk.builtin.tab import (
    Tab,
    _load_remote_targets,
    _populate_tab_target_fields,
    _resolve_tab_projects,
    _serialize_row,
)


def _no_reap():
    return patch.object(AgenticProcess, "reap_if_orphaned", new=AsyncMock(return_value=False))


@pytest.mark.timeout(30)  # do not increase timeout without approval
@pytest.mark.asyncio
async def test_entity_activity_timestamps_are_iso_tolerant_epoch_ms():
    from datetime import datetime

    iso = "2026-06-11T10:00:00+00:00"
    s = Shell(
        id=str(uuid.uuid4()),
        status="running",
        last_active_at=iso,
        last_edited_at=iso,
    )
    assert isinstance(s.last_active_at, int)
    expected = int(datetime.fromisoformat(iso).timestamp() * 1000)
    assert s.last_active_at == expected
    assert s.last_edited_at == expected
    s2 = Shell(
        id=str(uuid.uuid4()),
        status="running",
        last_active_at=1781085600001,
        last_edited_at=1781085600002,
    )
    assert s2.last_active_at == 1781085600001
    assert s2.last_edited_at == 1781085600002


@pytest.mark.timeout(30)  # do not increase timeout without approval
@pytest.mark.asyncio
async def test_agentic_process_owns_tab_order_across_reload():
    ap = AgenticProcess(id=str(uuid.uuid4()), tab_order=5)
    await ap.save()
    reloaded = await AgenticProcess.get_by_id(ap.id)
    assert reloaded.tab_order == 5
    assert "_prev_tab_order" not in (reloaded.context_data or {})


@pytest.mark.asyncio
async def test_tab_target_remote_batches_once_per_type():
    cloud = Docs(
        id=str(uuid.uuid4()),
        name=f"cloud_doc_{uuid.uuid4().hex[:6]}",
        remote=True,
    )
    local = Docs(
        id=str(uuid.uuid4()),
        name=f"local_doc_{uuid.uuid4().hex[:6]}",
        remote=False,
    )
    await cloud.save()
    await local.save()
    tabs = [
        Tab(id=str(uuid.uuid4()), target_type="markdown", target_id=cloud.id),
        Tab(id=str(uuid.uuid4()), target_type="markdown", target_id=local.id),
        Tab(id=str(uuid.uuid4()), target_type="markdown", target_id=str(uuid.uuid4())),
    ]

    try:
        with (
            patch.object(Docs, "get_all", new=AsyncMock(wraps=Docs.get_all)) as get_all,
            patch.object(
                Docs,
                "get_one",
                new=AsyncMock(side_effect=AssertionError("get_one is not allowed")),
            ),
        ):
            targets = await _load_remote_targets(tabs)
        _populate_tab_target_fields(tabs, targets)

        assert get_all.await_count == 1
        assert [tab.target_remote for tab in tabs] == [True, False, False]
        assert [_serialize_row(tab)["target_remote"] for tab in tabs] == [
            True,
            False,
            False,
        ]
    finally:
        await cloud.delete()
        await local.delete()


@pytest.mark.asyncio
async def test_tab_target_project_marks_a_guest_content_tab():
    """The content target's own project rides the response (never saved), so the
    chip can mark a guest tab; a plain terminal never carries one."""
    own, other = str(uuid.uuid4()), str(uuid.uuid4())
    # REAL Project rows: a target's stamp counts only when that project exists.
    await Project(id=own, name=f"tab-own-{own[:8]}").save()
    await Project(id=other, name=f"tab-other-{other[:8]}").save()
    doc_id, shell_id = str(uuid.uuid4()), str(uuid.uuid4())
    guest = Tab(id=str(uuid.uuid4()), target_type="markdown", target_id=doc_id, project_id=own)
    shell = Tab(id=str(uuid.uuid4()), target_type="shell", target_id=shell_id, project_id=own)
    targets = {
        ("markdown", doc_id): SimpleNamespace(project_id=other, remote=False),
        ("shell", shell_id): SimpleNamespace(project_id=other, remote=False),
    }
    await _resolve_tab_projects([guest, shell], targets)
    _populate_tab_target_fields([guest, shell], targets)
    assert guest.target_project_id == other
    assert shell.target_project_id is None
    assert _serialize_row(guest)["target_project_id"] == other


@pytest.mark.asyncio
async def test_tab_target_remote_is_not_persisted():
    tab = Tab(
        id=str(uuid.uuid4()),
        pointer=f"conversation|{uuid.uuid4()}",
        target_remote=True,
    )
    await tab.save()
    try:
        reloaded = await Tab.get_by_id(tab.id)
        assert reloaded is not None
        assert reloaded.target_remote is False
    finally:
        await tab.delete()


@pytest.mark.asyncio
async def test_history_lists_last_used_tabs_newest_first_closed_ones_included():
    from flow_sdk.builtin.tab import _http_history

    for left in await Tab.get_all():  # the tests share one database, and the history is every tab's
        await left.delete()

    def row(name, **fields):
        return Tab(id=str(uuid.uuid4()), pointer=f'{{"viewType":"settings","pointer":"{name}"}}', name=name, **fields)

    old = row("old", last_active_at=1000, visible=False)
    new = row("new", last_active_at=3000)
    mid = row("mid", last_active_at=2000)
    never_used = row("never-used")
    nested = row("nested", last_active_at=4000, parent_tab_id=new.id)
    folded = row("folded", last_active_at=4500, folded_into_tab_id=new.id)
    gone = row("gone", last_active_at=5000, target_type="shell", target_id=str(uuid.uuid4()))
    for tab in (old, new, mid, never_used, nested, folded, gone):
        await tab.save()

    assert [t["name"] for t in (await _http_history(Tab, limit=30)).data["tabs"]] == ["new", "mid", "old"]
    assert [t["name"] for t in (await _http_history(Tab, limit=2)).data["tabs"]] == ["new", "mid"]
