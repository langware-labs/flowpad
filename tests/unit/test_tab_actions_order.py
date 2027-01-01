"""End-to-end ordering behavior of the backend tab actions (real DB, no mocks).

Drives the actual action handlers (`_http_new_tab`/`_http_list`/`_http_order`/
`_http_close`) — the same functions the graph router dispatches — and asserts the
global order, the opener-insert, the per-project filtered view, and reorder/close.
Complements the pure `test_tab_order.py` parity matrix with the persistence layer.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

import pytest

from flow_sdk.api.api_types.api_field import APIField
from flow_sdk.builtin.tab import (
    _PENDING_TEARDOWNS,
    Tab,
    _build_list,
    _http_close,
    _http_close_many,
    _http_close_preview,
    _http_move_out,
    _http_new_tab,
    _http_order,
    _http_set_name,
    _http_transition,
    drain_pending_teardowns,
    ensure_tab,
    tab_id_for,
)
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.db import get_db_driver
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer import FSIndexer, IndexerOptions
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.request_context.request_info import RequestInfo

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


#: The project ids these ordering tests scope their tabs to, as REAL Project rows
#: (minted in ``_ensure_test_projects``). They were once bare ``"p1"``/``"pA"``
#: strings backed by nothing, which survived only on the reaper's since-removed
#: non-UUID exemption — see ``test_missing_project_cleanup_reaps_non_uuid_project_id``
#: in ``test_tab_entity.py`` for that story. They are UUIDs here because a Project
#: id MUST be a valid TypeId: the entity layer rejects ``Project(id="p1")`` with
#: ValueError, which is why a non-UUID ``project_id`` can never resolve.
P1 = "11111111-1111-4111-8111-111111111111"
PA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
_TEST_PROJECT_IDS = (P1, PA, PB)


@pytest.fixture(scope="module", autouse=True)
async def _ensure_test_projects():
    """The three projects these tests scope to, minted ONCE for the module.

    Without real rows the missing-project reaper hard-deletes their tabs mid-list
    and every order assertion sees an empty strip. Module-scoped because the rows
    never change and are never torn down — per-test it re-queried all three before
    each test to no effect. Kept separate from ``_clean_visible_tabs``, which is
    genuinely per-test; folding them would drag this back to function scope."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    for pid in _TEST_PROJECT_IDS:
        if await Project.get_one({"id": pid}) is None:
            await Project(id=pid, name=f"tab-order-{pid[:8]}").save()


@pytest.fixture(autouse=True)
async def _clean_visible_tabs():
    """Session SQLite is shared across tests; start each with no visible tabs so
    exact-order assertions aren't polluted by other tests' rows. Drain any
    background teardowns spawned by ``_http_close`` so the loop closes clean."""
    for tab in await Tab.get_all({"visible": True}):
        tab.visible = False
        await tab.save()
    yield
    await drain_pending_teardowns()


async def _order(project: str | None = None) -> list[str]:
    return [r["id"] for r in await _build_list(project)]


async def test_ensure_tab_assigns_contiguous_global_order() -> None:
    a = await ensure_tab("p/a", project_id=P1)
    b = await ensure_tab("p/b", project_id=P1)
    c = await ensure_tab("p/c", project_id=P1)
    assert (a.tab_order, b.tab_order, c.tab_order) == (0, 1, 2)
    assert await _order(P1) == [a.id, b.id, c.id]


async def test_new_tab_opener_inserts_after_opener() -> None:
    a = await ensure_tab("o/a", project_id=P1)
    await ensure_tab("o/b", project_id=P1)
    await ensure_tab("o/c", project_id=P1)
    # A new tab opened from within `a` lands immediately after `a`.
    await _http_new_tab(Tab, pointer="o/x", project_id=P1, after_tab_id=a.id)
    xid = tab_id_for("o/x")
    order = await _order(P1)
    assert order.index(xid) == order.index(a.id) + 1


async def test_new_tab_reports_created_only_for_a_minted_row() -> None:
    pointer = f"created/{uuid.uuid4()}"
    first = await _http_new_tab(Tab, pointer=pointer, project_id=P1)
    again = await _http_new_tab(Tab, pointer=pointer, project_id=P1)
    await (await Tab.get_one({"id": tab_id_for(pointer)})).close()
    reshown = await _http_new_tab(Tab, pointer=pointer, project_id=P1)
    assert [r.data["created"] for r in (first, again, reshown)] == [True, False, False]


async def test_reopen_keeps_slot() -> None:
    a = await ensure_tab("r/a", project_id=P1)
    b = await ensure_tab("r/b", project_id=P1)
    c = await ensure_tab("r/c", project_id=P1)
    before = await _order(P1)
    await b.close()
    again = await ensure_tab("r/b", project_id=P1)  # reopen same pointer
    assert again.id == b.id
    assert await _order(P1) == before == [a.id, b.id, c.id]


async def test_open_tab_moves_beside_an_explicit_opener() -> None:
    # A show of an already-open tab from a second session lands beside that session.
    first = await ensure_tab("m/first-session", project_id=P1)
    await ensure_tab("m/filler", project_id=P1)
    second = await ensure_tab("m/second-session", project_id=P1)
    shown = await ensure_tab("m/shown", project_id=P1, after_tab_id=first.id)
    await ensure_tab("m/shown", project_id=P1, after_tab_id=second.id)
    order = await _order(P1)
    assert order.index(shown.id) == order.index(second.id) + 1
    await ensure_tab("m/shown", project_id=P1)  # no opener: keeps its slot
    assert await _order(P1) == order


async def test_order_action_reorders_globally() -> None:
    a = await ensure_tab("d/a", project_id=P1)
    b = await ensure_tab("d/b", project_id=P1)
    c = await ensure_tab("d/c", project_id=P1)
    # Move c to the very front (after=None, before=a).
    await _http_order(Tab, reorder_tab_id=c.id, after_tab_id=None, before_tab_id=a.id)
    assert await _order(P1) == [c.id, a.id, b.id]


async def test_order_action_reorders_a_hosts_children() -> None:
    host, _ = await _vibe_host()
    a, b, c = [
        await ensure_tab('{"viewType":"editor","pointer":"n/%s.md"}' % x, project_id=P1, parent_tab_id=host.id)
        for x in "abc"
    ]
    await _http_order(Tab, reorder_tab_id=a.id, after_tab_id=b.id, before_tab_id=c.id)
    assert [i for i in await _order(P1) if i != host.id] == [b.id, a.id, c.id]


async def test_list_scopes_each_tab_to_exactly_one_view() -> None:
    # Each tab belongs to EXACTLY one scope — a projectless ("global") tab appears
    # only in the None (no active project) view, never inside a project's strip.
    a = await ensure_tab("f/a", project_id=PA)
    s = await ensure_tab("f/s", project_id=None)  # projectless (settings-like)
    bproj = await ensure_tab("f/b", project_id=PB)
    pa = await _order(PA)
    pb = await _order(PB)
    none_view = await _order(None)
    assert a.id in pa and s.id not in pa and bproj.id not in pa  # projectless no longer bleeds in
    assert bproj.id in pb and s.id not in pb and a.id not in pb
    assert none_view == [s.id]  # only projectless in the Global (no active project) view


async def test_close_action_drops_from_list() -> None:
    a = await ensure_tab("c/a", project_id=P1)
    b = await ensure_tab("c/b", project_id=P1)
    await _http_close(b)
    assert await _order(P1) == [a.id]


async def test_close_action_is_not_starved_by_index_orphan_discovery(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long read-only index sweep must not own SQLite's writer slot."""
    tab = await ensure_tab("c/during-index-sweep", project_id=P1)
    driver = get_db_driver()
    real_list_sources = driver.list_entity_sources_by_type
    close_requested = asyncio.Event()
    close_done = asyncio.Event()
    gated = False

    async def gate_orphan_discovery(type_name: str):
        nonlocal gated
        if type_name == str(RecordType.MARKDOWN) and not gated:
            gated = True
            close_requested.set()
            await close_done.wait()
        return await real_list_sources(type_name)

    monkeypatch.setattr(driver, "list_entity_sources_by_type", gate_orphan_discovery)

    async def close_during_sweep() -> None:
        await close_requested.wait()
        await _http_close(tab)
        close_done.set()

    root = tmp_path / "empty-project"
    root.mkdir()
    indexer = FSIndexer(
        roots=[FSRef(root, record_type=RecordType.USER_HOME_FOLDER, scope="user")]
    )
    await asyncio.gather(
        indexer.index(
            IndexerOptions(verbose=False, types=[RecordType.MARKDOWN])
        ),
        close_during_sweep(),
    )

    assert gated, "the regression must exercise orphan discovery"
    assert (await Tab.get_one({"id": tab.id})).visible is False


async def test_close_many_durably_hides_every_tab_before_acknowledging() -> None:
    a = await ensure_tab("cm/a", project_id=P1)
    b = await ensure_tab("cm/b", project_id=P1)
    c = await ensure_tab("cm/c", project_id=P1)

    await _http_close_many(Tab, tab_ids=[a.id, b.id, a.id], project=P1)

    assert await _order(P1) == [c.id]
    assert (await Tab.get_one({"id": a.id})).visible is False
    assert (await Tab.get_one({"id": b.id})).visible is False


# ── Background teardown (fast close) ─────────────────────────────────────────

# Per-probe gates keyed by entity id — asyncio.Event is loop-bound, so tests
# create them at run time instead of on the (import-time) class.
_GATES: dict[str, asyncio.Event] = {}


class _BlockingTeardownProbe(Entity):
    """Target whose teardown blocks until its gate opens — proves ``_http_close``
    responds before teardown and that ``ensure_tab`` waits out a pending one."""

    type: str = APIField(default="tab_blocking_teardown_probe")
    torn_down: bool = APIField(default=False)

    async def teardown_for_tab(self) -> None:
        await _GATES[self.id].wait()
        self.torn_down = True
        await self.save()


class _RaisingTeardownProbe(Entity):
    type: str = APIField(default="tab_raising_teardown_probe")

    async def teardown_for_tab(self) -> None:
        raise RuntimeError("teardown boom")


async def _blocking_probe_tab(pointer: str) -> tuple[_BlockingTeardownProbe, Tab, asyncio.Event]:
    probe = _BlockingTeardownProbe(id=str(uuid.uuid4()))
    await probe.save()
    gate = asyncio.Event()
    _GATES[probe.id] = gate
    tab = await ensure_tab(
        pointer, target_type=probe.get_type(), target_id=probe.id, project_id=P1
    )
    return probe, tab, gate


async def test_close_action_closes_a_hosts_children_in_one_broadcast() -> None:
    host = await ensure_tab('{"viewType":"vibe","pointer":"agentic_process-%s"}' % uuid.uuid4(), project_id=P1)
    child = await ensure_tab('{"viewType":"editor","pointer":"h/child.md"}', project_id=P1, parent_tab_id=host.id)
    other = await ensure_tab("h/other", project_id=P1)
    await _http_close(host)
    assert await _order(P1) == [other.id]
    reloaded = await Tab.get_one({"id": child.id})
    assert reloaded is not None and reloaded.visible is False


async def test_close_many_closes_hosts_children_too() -> None:
    host = await ensure_tab('{"viewType":"vibe","pointer":"agentic_process-%s"}' % uuid.uuid4(), project_id=P1)
    await ensure_tab('{"viewType":"editor","pointer":"m/child.md"}', project_id=P1, parent_tab_id=host.id)
    keep = await ensure_tab("m/keep", project_id=P1)
    await _http_close_many(Tab, tab_ids=[host.id], project=P1)
    assert await _order(P1) == [keep.id]


async def test_reopening_a_host_beside_an_opener_brings_back_children_closed_with_it() -> None:
    # A Vibe tab with two children; the user closes child A on its own, then the
    # whole tab (child B goes with it). Reopening it from another tab lands it
    # right after that tab, with B back and A still closed.
    host_ptr = '{"viewType":"vibe","pointer":"agentic_process-%s"}' % uuid.uuid4()
    first = await ensure_tab("r/first", project_id=P1)
    host = await ensure_tab(host_ptr, project_id=P1)
    child_a = await ensure_tab('{"viewType":"editor","pointer":"r/a.md"}', project_id=P1, parent_tab_id=host.id)
    child_b = await ensure_tab('{"viewType":"editor","pointer":"r/b.md"}', project_id=P1, parent_tab_id=host.id)
    opener = await ensure_tab("r/opener", project_id=P1)

    await _http_close(await Tab.get_one({"id": child_a.id}))
    # Closing a whole project enumerates the children alongside the parent.
    await _http_close_many(Tab, [host.id, child_b.id])
    assert await _order(P1) == [first.id, opener.id]

    await _http_new_tab(Tab, pointer=host_ptr, project_id=P1, after_tab_id=opener.id)

    assert await _order(P1) == [first.id, opener.id, host.id, child_b.id]
    a = await Tab.get_one({"id": child_a.id})
    assert a is not None and a.visible is False, "a child closed on its own stays closed"


async def test_reopening_a_host_with_no_opener_keeps_its_slot() -> None:
    host_ptr = '{"viewType":"vibe","pointer":"agentic_process-%s"}' % uuid.uuid4()
    host = await ensure_tab(host_ptr, project_id=P1)
    child = await ensure_tab('{"viewType":"editor","pointer":"s/c.md"}', project_id=P1, parent_tab_id=host.id)
    other = await ensure_tab("s/other", project_id=P1)
    await _http_close(await Tab.get_one({"id": host.id}))

    await ensure_tab(host_ptr, project_id=P1)

    assert await _order(P1) == [host.id, child.id, other.id]


async def _vibe_host() -> tuple[Tab, str]:
    from flow_sdk.builtin.agentic_process import AgenticProcess

    process = AgenticProcess(project_id=P1)
    await process.save()
    proc = f"agentic_process-{process.id}"
    pointer = '{"viewType":"vibe","pointer":"%s","tabHash":"shell|%s"}' % (proc, proc)
    return await ensure_tab(pointer, target_type=process.type, target_id=process.id, project_id=P1), proc


async def test_switching_a_vibe_tab_to_its_terminal_carries_its_children_out() -> None:
    host, proc = await _vibe_host()
    child = await ensure_tab('{"viewType":"editor","pointer":"t/c.md"}', project_id=P1, parent_tab_id=host.id)
    await ensure_tab("t/other", project_id=P1)

    await _http_transition(host, "advanced", "switch", 0)

    moved = await Tab.get_one({"id": child.id})
    assert moved is not None and moved.parent_tab_id is None and moved.visible is True
    ids = await _order(P1)
    assert ids.index(child.id) == ids.index(host.id) + 1, "carried out right after the terminal tab"


async def test_a_tab_carried_out_of_vibe_is_the_documents_own_tab_and_goes_back_in() -> None:
    # Out of Vibe a nested tab keeps its row (keyed to its host). Opening the same
    # document un-nested lands on that row — no second tab — and when the session
    # goes back into Vibe the row is nested again. One the user closed stays closed.
    host, proc = await _vibe_host()
    doc = "t/%s.md" % uuid.uuid4()
    nested = '{"viewType":"editor","pointer":"%s","tabHash":"editor|%s|@%s"}'
    child = await ensure_tab(nested % (doc, doc, proc), project_id=P1, parent_tab_id=host.id)
    gone = await ensure_tab(nested % ("t/gone.md", "t/gone.md", proc), project_id=P1, parent_tab_id=host.id)

    await _http_transition(host, "advanced", "switch", 0)
    own = await ensure_tab('{"viewType":"editor","pointer":"%s"}' % doc, project_id=P1)
    assert own.id == child.id and own.parent_tab_id is None, "the carried-out row is the document's tab"
    await (await Tab.get_one({"id": gone.id})).close()

    await _http_transition(host, "vibe", "switch", 1)
    back = await Tab.get_one({"id": child.id})
    closed = await Tab.get_one({"id": gone.id})
    assert back is not None and back.parent_tab_id == host.id and back.visible is True
    assert closed is not None and closed.visible is False, "closed while out: it does not come back"


async def test_a_child_whose_document_is_already_a_tab_closes_into_it_on_the_way_out() -> None:
    host, proc = await _vibe_host()
    doc = "t/%s.md" % uuid.uuid4()
    own = await ensure_tab('{"viewType":"editor","pointer":"%s"}' % doc, project_id=P1)
    child = await ensure_tab(
        '{"viewType":"editor","pointer":"%s","tabHash":"editor|%s|@%s"}' % (doc, doc, proc), project_id=P1, parent_tab_id=host.id
    )

    await _http_transition(host, "advanced", "switch", 0)

    folded = await Tab.get_one({"id": child.id})
    assert folded is not None and folded.visible is False, "one document, one tab"
    assert (await Tab.get_one({"id": own.id})).visible is True


async def test_a_nested_tab_moved_out_lands_in_the_drop_gap_and_stays_out() -> None:
    doc = "t/%s.md" % uuid.uuid4()
    first = await ensure_tab("m/first", project_id=P1)
    second = await ensure_tab("m/second", project_id=P1)
    host, proc = await _vibe_host()
    nested = '{"viewType":"editor","pointer":"%s","tabHash":"editor|%s|@%s"}' % (doc, doc, proc)
    child = await ensure_tab(nested, project_id=P1, parent_tab_id=host.id, name="Mine")

    moved_id = (await _http_move_out(child, after_tab_id=first.id, before_tab_id=second.id)).data["tab_id"]

    assert await _order(P1) == [first.id, moved_id, second.id, host.id]
    # Through the terminal and back into Vibe: the workspace does not take it back.
    await _http_transition(host, "advanced", "switch", 0)
    await _http_transition(host, "vibe", "switch", 1)
    moved = await Tab.get_one({"id": moved_id})
    assert moved is not None and moved.visible and moved.parent_tab_id is None and moved.name == "Mine"


async def test_moving_out_a_document_that_has_its_own_tab_moves_that_tab() -> None:
    proc = "agentic_process-%s" % uuid.uuid4()
    doc = "t/%s.md" % uuid.uuid4()
    own = await ensure_tab('{"viewType":"editor","pointer":"%s"}' % doc, project_id=P1)
    host = await ensure_tab('{"viewType":"vibe","pointer":"%s","tabHash":"shell|%s"}' % (proc, proc), project_id=P1)
    nested = '{"viewType":"editor","pointer":"%s","tabHash":"editor|%s|@%s"}' % (doc, doc, proc)
    child = await ensure_tab(nested, project_id=P1, parent_tab_id=host.id)

    moved_id = (await _http_move_out(child, after_tab_id=host.id)).data["tab_id"]

    assert moved_id == own.id
    assert await _order(P1) == [host.id, own.id]


async def _confirmed_stop(tab: Tab) -> None:
    running = (await _http_close_preview(Tab, [tab.id])).data["running"]
    assert len(running) == 1
    await _http_close(tab, disposition="stop", confirmed={tab.id: running[0]["generation"]})


async def test_preview_and_unconfirmed_close_never_stop_work() -> None:
    probe, tab, gate = await _blocking_probe_tab("bg/hide")
    gate.set()
    stale = await _http_close(tab, disposition="stop", confirmed={tab.id: "old"})
    assert stale.status == "FAIL" and (await Tab.get_one({"id": tab.id})).visible
    await _http_close(tab)
    await drain_pending_teardowns()
    assert not (await _BlockingTeardownProbe.get_one({"id": probe.id})).torn_down


async def test_stop_preview_is_bound_to_the_runtime_that_was_shown(tmp_path) -> None:
    from flow_sdk.builtin.agentic_process import AgenticProcess

    from ._graph_client import call_local

    proc = AgenticProcess(workdir=str(tmp_path), status="ready.background", pty_mode=False)
    await proc.save()
    tab = await ensure_tab(f"shell|agentic_process-{proc.id}", target_type=proc.type, target_id=proc.id)
    preview = await call_local("POST", "tab/close_preview", json={"tab_ids": [tab.id]})
    (entry,) = preview.json()["data"]["running"]
    await Tab._db.update_existing_data_fields(proc.id, proc.type, {"session_id": "replacement"})
    payload = {"disposition": "stop", "confirmed": {tab.id: entry["generation"]}}
    result = await call_local("POST", f"tab/{tab.id}/close", json=payload)
    assert result.status_code == 409, result.text
    assert (await Tab.get_one({"id": tab.id})).visible


@pytest.mark.parametrize(
    ("status", "working"),
    [("working", True), ("ready.background", True), ("ready", False), ("waiting.question", False)],
)
async def test_close_preview_reports_work_from_the_session_status(tmp_path, status: str, working: bool) -> None:
    from flow_sdk.builtin.agentic_process import AgenticProcess

    proc = AgenticProcess(workdir=str(tmp_path), status=status, pty_mode=True)
    await proc.save()
    tab = await ensure_tab(f"shell|agentic_process-{proc.id}", target_type=proc.type, target_id=proc.id)
    (row,) = (await _http_close_preview(Tab, [tab.id])).data["running"]
    assert row["working"] is working


@pytest.mark.parametrize("action", ["close", "close_many"])
async def test_closing_the_tab_takes_its_session_off_needs_you_until_the_next_turn(tmp_path, action: str) -> None:
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.session_status import StatusEvent

    from ._graph_client import call_local

    proc = AgenticProcess(workdir=str(tmp_path), pty_mode=False, visible=True)
    await proc.save()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    tab = await ensure_tab(f"shell|agentic_process-{proc.id}", target_type=proc.type, target_id=proc.id)
    assert (await AgenticProcess.get_by_id(proc.id)).needs_you is True

    path, body = (f"tab/{tab.id}/close", {}) if action == "close" else ("tab/close_many", {"tab_ids": [tab.id]})
    result = await call_local("POST", path, json=body)
    assert result.status_code == 200, result.text
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.needs_you) == ("ready.done", False)

    await stored.transition(StatusEvent.TURN_STARTED)
    await stored.transition(StatusEvent.TURN_ENDED)
    assert (await AgenticProcess.get_by_id(proc.id)).needs_you is True


async def test_http_close_returns_before_teardown() -> None:
    probe, tab, gate = await _blocking_probe_tab("bg/a")
    try:
        # Responds while the gate is still shut: tab hidden, teardown not yet run.
        await _confirmed_stop(tab)
        reloaded_tab = await Tab.get_one({"id": tab.id})
        assert reloaded_tab.visible is False
        assert (await _BlockingTeardownProbe.get_one({"id": probe.id})).torn_down is False
    finally:
        gate.set()
    await drain_pending_teardowns()
    assert (await _BlockingTeardownProbe.get_one({"id": probe.id})).torn_down is True


async def test_http_close_logs_teardown_failure(caplog: pytest.LogCaptureFixture) -> None:
    probe = _RaisingTeardownProbe(id=str(uuid.uuid4()))
    await probe.save()
    tab = await ensure_tab(
        "bg/fail", target_type=probe.get_type(), target_id=probe.id, project_id=P1
    )
    with caplog.at_level(logging.WARNING, logger="flow_sdk.builtin.tab"):
        await _confirmed_stop(tab)  # must not raise despite the failing teardown
        await drain_pending_teardowns()
        await asyncio.sleep(0)  # let the done-callback run
    assert tab.id not in _PENDING_TEARDOWNS
    assert any("tab teardown failed" in rec.message for rec in caplog.records)


async def test_reopen_waits_for_pending_teardown() -> None:
    probe, tab, gate = await _blocking_probe_tab("bg/reopen")
    try:
        await _confirmed_stop(tab)
        reopen = asyncio.create_task(
            ensure_tab(
                "bg/reopen", target_type=probe.get_type(), target_id=probe.id, project_id=P1
            )
        )
        await asyncio.sleep(0.05)
        assert not reopen.done(), "reopen must block behind the in-flight teardown"
    finally:
        gate.set()
    again = await reopen
    assert again.id == tab.id
    assert again.visible is True


async def test_display_row_reap_keeps_order_contiguous() -> None:
    # A legacy display row wedged mid-order is reaped by the list read; the
    # global order must stay gap-free so the next insert lands contiguously.
    from flow_sdk.builtin.tab import _build_tab_list

    a = await ensure_tab("g/a", project_id=P1)
    legacy = Tab(
        id=tab_id_for('{"viewType": "display", "pointer": "agentic_process-g"}'),
        pointer='{"viewType": "display", "pointer": "agentic_process-g"}',
        target_type="agentic_process",
        target_id="g",
        project_id=P1,
        visible=True,
        tab_order=1,
    )
    await legacy.save()
    c = await ensure_tab("g/c", project_id=P1)

    await _build_tab_list(P1)  # reaps the display row
    assert await _order(P1) == [a.id, c.id]
    d = await ensure_tab("g/d", project_id=P1)
    order = await _order(P1)
    assert order == [a.id, c.id, d.id] or order.index(d.id) == order.index(c.id) + 1


class _Window:
    """An open window as ``_active_connections`` holds it, counting its tabs pings."""

    def __init__(self) -> None:
        self.ws = self
        self.pings = 0

    async def send_text(self, message: str) -> None:
        self.pings += "tabs_changed" in message


@pytest.mark.parametrize("write", ["new_tab", "set_name"])
@pytest.mark.parametrize(
    ("ping_caller", "named", "pinged"),
    [
        (False, "caller", {"other"}),
        (True, "caller", {"caller", "other"}),
        (False, "", {"caller", "other"}),
    ],
    ids=["opted-out-caller-skipped", "default-pings-everyone", "no-connection-id-pings-everyone"],
)
async def test_a_tab_write_leaves_out_only_a_caller_that_opted_out(monkeypatch, write, ping_caller, named, pinged) -> None:
    """A write that says ``ping_caller=False`` and names its connection is the one window
    not pinged: it re-reads the list itself. Everyone else depends on the ping."""
    from flow_sdk.server.routes import websocket as ws_routes  # noqa: PLC0415

    tab = await ensure_tab(f"ping/{uuid.uuid4()}", project_id=P1)
    windows = {"caller": _Window(), "other": _Window()}
    monkeypatch.setattr(ws_routes, "_active_connections", windows)

    async def post_data() -> dict:
        return {"name": "renamed"}

    request = RequestInfo()
    request.initiator_connection_id = named
    request.get_post_data = post_data
    monkeypatch.setattr("flow_sdk.request_context.methods.get_current_request_info", lambda: request)

    if write == "new_tab":
        await _http_new_tab(Tab, pointer=f"ping/{uuid.uuid4()}", project_id=P1, ping_caller=ping_caller)
    else:
        await _http_set_name(tab, ping_caller=ping_caller)

    assert {name for name, window in windows.items() if window.pings} == pinged
