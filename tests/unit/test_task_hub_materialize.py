"""The hub→local materialize boundary must not damage the local row.

Two regressions, both observed live on dev-1/dev-2:

* ``upsert_from_hub_child`` used a blind ``model_validate``, so the local
  ``asset_ref`` was dropped. Since the ORIGIN also receives an op for the child
  it just created, it clobbered its own row and the next save re-derived the
  folder under the parent — producing ``<task>/agentic-assets/task/<task>/``.
* a hub payload built from the DB row carries blob fields EMPTY, and ``""`` is
  not ``None`` — merging it blanked the task body on every status flip.
"""

from __future__ import annotations

import pytest

from flow_sdk.builtin.task import Task


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_upsert_from_hub_child_keeps_the_local_asset_ref(monkeypatch):
    local = Task(id="child-1", title="Ship it", parent_id="parent-1", remote=True)
    local.asset_ref = "/home/me/agentic-assets/task/ship_it--m-child1ab"
    saved: dict = {}

    async def fake_get_one(cls, query):
        return local

    async def fake_save(self, *args, **kwargs):
        saved["asset_ref"] = self.asset_ref
        return self

    monkeypatch.setattr(Task, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Task, "save", fake_save)
    async def fake_edge(self):
        return True

    monkeypatch.setattr(Task, "ensure_child_edge", fake_edge)

    # The hub echoes the SENDER's path (or nothing at all) — neither may land.
    await Task.upsert_from_hub_child(
        {"id": "child-1", "title": "Ship it", "asset_ref": "/other/machine/tasks/ship_it"},
        "task-parent-1",
    )

    assert saved["asset_ref"] == "/home/me/agentic-assets/task/ship_it--m-child1ab"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_materialize_remote_task_keeps_the_body_when_the_hub_sends_empty(monkeypatch):
    from flow_sdk.app.actions.task_receive import materialize_remote_task

    existing = Task(id="t-1", title="Ship it", description="the issue text", remote=True)
    saved: dict = {}

    async def fake_get_one(cls, query):
        return existing

    async def fake_save(self, *args, **kwargs):
        saved["description"] = self.description
        return self

    monkeypatch.setattr(Task, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Task, "save", fake_save)
    monkeypatch.setattr(Task, "is_stale", staticmethod(lambda existing, data: True))

    out = await materialize_remote_task(
        {"id": "t-1", "title": "Ship it", "status": "in_progress", "description": ""},
        someone_typeid=None,
    )

    assert out.status == "in_progress", "the field the assignee owns must still land"
    assert out.description == "the issue text"
    assert saved.get("description", "the issue text") == "the issue text"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_materialize_remote_task_never_adopts_the_hubs_expand(monkeypatch):
    """A JSON hub projection must not leave ``expand`` as a plain dict.

    It no longer can: ``expand`` is declared ``Sharing.PRIVATE`` — a local query
    projection the hub has no say over — so the payload's value is dropped before
    either the create or the merge branch can adopt it. This test used to assert
    the incoming dict was VALIDATED into an ``EntityExpansion``; the guarantee is
    now stronger (it is never adopted at all), so it asserts that instead while
    keeping the original regression: the accessor that crashed in the live hub
    bridge must not crash.
    """
    from flow_sdk.app.actions.task_receive import materialize_remote_task

    existing = Task(id="t-1", title="Ship it", remote=True)
    local_expand = existing.expand
    saved: dict = {}

    async def fake_get_one(cls, query):
        return existing

    async def fake_save(self, *args, **kwargs):
        saved["expand"] = self.expand
        # Exercise the exact accessor that crashed in the live hub bridge.
        saved["expanded_blobs"] = self.is_expanded_blobs()
        return self

    monkeypatch.setattr(Task, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Task, "save", fake_save)
    monkeypatch.setattr(Task, "is_stale", staticmethod(lambda existing, data: True))

    out = await materialize_remote_task(
        {
            "id": "t-1",
            "title": "Ship it",
            "status": "in_progress",
            "expand": {"expansions": ["blobs"]},
        },
        someone_typeid=None,
    )

    assert out.status == "in_progress", "hub-owned fields still land"
    assert out.expand is local_expand, "the hub's expand is never adopted"
    assert not isinstance(saved["expand"], dict), "a raw dict must never reach the accessor"
    assert saved["expanded_blobs"] in (True, False)  # it did not raise — the original bug


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
@pytest.mark.parametrize("row", [{"assignee_id": "dana-id", "assignee": None}, {"assignee_id": "dana-id"}])
async def test_a_hand_over_by_id_does_not_keep_the_previous_persons_email(monkeypatch, row):
    """The hub's row names the new assignee by id alone — the email is null, or left out of an update that
    names only what changed: the old assignee's email must not stay beside the new id."""
    from flow_sdk.app.actions.task_receive import materialize_remote_task

    existing = Task(id="t-1", title="Ship it", assignee_id="bob-id", assignee="bob@example.com", remote=True)

    async def fake_get_one(cls, query):
        return existing

    async def fake_save(self, *args, **kwargs):
        return self

    monkeypatch.setattr(Task, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Task, "save", fake_save)
    monkeypatch.setattr(Task, "is_stale", staticmethod(lambda existing, data: True))

    out = await materialize_remote_task({"id": "t-1", "title": "Ship it", **row}, someone_typeid=None)

    assert (out.assignee_id, out.assignee) == ("dana-id", None)
