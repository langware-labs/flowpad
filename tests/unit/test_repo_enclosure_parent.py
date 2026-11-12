"""PR3: a nested repo asset re-indexed purely from disk inherits its parent from
physical enclosure — the safety net when no ``entities.json`` envelope is present.

Fast: real fs + real DB + real FSIndexer, no mocks/network.
"""

import pytest

import flow_sdk.fs_store.indexer.registrations  # noqa: F401

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase without approval


@pytest.fixture
def env(sandbox_env):
    return sandbox_env


async def test_nested_child_parent_derived_from_enclosure(env):
    from flow_sdk.builtin.flow_message_bundle import _reindex_root
    from flow_sdk.builtin.task import Task
    from flow_sdk.fs_store.record_types import RecordType

    home = env / "home"
    parent = Task(title="P", status="in_progress")
    await parent.save(notify=False)
    child = Task(title="C", status="in_progress", parent_type_id=f"task-{parent.id}")
    await child.save(notify=False)
    await _reindex_root(home, RecordType.USER_HOME_FOLDER, types=(RecordType.TASK,))

    # Drop the rows — a purely-from-disk re-index must re-derive the parent link
    # from physical nesting (there is NO entities.json in this pure-index path).
    await (await Task.get_one({"id": child.id})).destroy()
    await (await Task.get_one({"id": parent.id})).destroy()
    assert await Task.get_one({"id": child.id}) is None

    await _reindex_root(home, RecordType.USER_HOME_FOLDER, types=(RecordType.TASK,))
    c2 = await Task.get_one({"id": child.id})
    p2 = await Task.get_one({"id": parent.id})
    assert p2 is not None and c2 is not None, "both levels must re-materialize from disk"
    assert c2.parent_type_id == f"task-{parent.id}", "child lost enclosure-derived parent"
    # A top-level asset has no enclosure parent.
    assert not p2.parent_type_id
