"""Phase 2: materialize_flow_message single write path.

Verifies the unified producer:

* appends one typed Pointer per call to the canonical conversation.jsonl,
* projects ``message_count`` onto the Conversation entity,
* is idempotent on the same FlowMessage id,
* dispatches WS sync in the load-bearing order (FM CREATE → Conversation
  UPDATE) without raising when notify=False.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from flow_sdk.app.actions.materialize_flow_message import (
    ensure_conversation_entity,
    materialize_flow_message,
)
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.fs_store.operations.conversation import default_jsonl_path
from flow_sdk.fs_store.pointer import Pointer
from flow_sdk.fs_store.type_id import TypeId


_CONV_ID = "aaaa1111-2222-3333-4444-555555555551"
_TASK_ID = "bbbb1111-2222-3333-4444-555555555552"
_FM_ID = "cccc1111-2222-3333-4444-555555555553"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_appends_one_pointer_and_projects_count(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "flow_sdk.fs_store.record_paths.get_default_records_data_root",
        lambda: tmp_path,
    )

    canonical = default_jsonl_path(_CONV_ID)
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text("")

    conv = Conversation(context_entities=[f"task-{_TASK_ID}"])
    conv.id = _CONV_ID

    saved_fm = FlowMessage.model_validate({"id": _FM_ID, "text": "hi"})

    refreshed_conv = Conversation(context_entities=[f"task-{_TASK_ID}"])
    refreshed_conv.id = _CONV_ID

    with (
        patch.object(FlowMessage, "get_one", new=AsyncMock(return_value=None)),
        patch.object(FlowMessage, "save", new=AsyncMock(return_value=saved_fm)),
        patch.object(Conversation, "get_one", new=AsyncMock(return_value=conv)),
        patch(
            "flow_sdk.app.actions.materialize_flow_message.advance_projection",
            new=AsyncMock(return_value=None),
        ),
    ):
        result = await materialize_flow_message(
            {"id": _FM_ID, "text": "hi"},
            conversation_id=_CONV_ID,
            someone_typeid=None,
        )

    assert result.id == _FM_ID
    lines = [l for l in canonical.read_text().splitlines() if l.strip()]
    assert len(lines) == 1
    ptr = Pointer.from_jsonl_line(lines[0])
    assert ptr.id == _FM_ID
    assert ptr.type == "flow_message"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_idempotent_on_same_fm_id(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "flow_sdk.fs_store.record_paths.get_default_records_data_root",
        lambda: tmp_path,
    )

    canonical = default_jsonl_path(_CONV_ID)
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text("")

    conv = Conversation(context_entities=[f"task-{_TASK_ID}"])
    conv.id = _CONV_ID

    existing_fm = FlowMessage.model_validate({"id": _FM_ID, "text": "hi"})

    with (
        patch.object(FlowMessage, "get_one", new=AsyncMock(return_value=existing_fm)),
        patch.object(FlowMessage, "save", new=AsyncMock(return_value=existing_fm)),
        patch.object(Conversation, "get_one", new=AsyncMock(return_value=conv)),
        patch(
            "flow_sdk.app.actions.materialize_flow_message.advance_projection",
            new=AsyncMock(return_value=None),
        ),
    ):
        await materialize_flow_message(
            {"id": _FM_ID, "text": "hi"},
            conversation_id=_CONV_ID,
            someone_typeid=None,
        )
        await materialize_flow_message(
            {"id": _FM_ID, "text": "hi"},
            conversation_id=_CONV_ID,
            someone_typeid=None,
        )

    lines = [l for l in canonical.read_text().splitlines() if l.strip()]
    assert len(lines) == 1, f"expected 1 pointer, got {len(lines)}: {lines!r}"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_notify_updates_the_ui_in_process_and_sends_no_webhook(monkeypatch, tmp_path):
    """The UI learns of a materialized message from ``notify_updated`` in this process.

    It used to also fire two ``send_resource_sync`` EVENTs, each one a child interpreter per
    running instance POSTing ``/webhook/listen`` - 27 processes per message on a 9-instance
    machine, competing with the send itself (local create+send 302-428ms, 108ms without them),
    for a receiver that routed them nowhere."""
    monkeypatch.setattr(
        "flow_sdk.fs_store.record_paths.get_default_records_data_root",
        lambda: tmp_path,
    )

    canonical = default_jsonl_path(_CONV_ID)
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text("")

    conv = Conversation(context_entities=[f"task-{_TASK_ID}"])
    conv.id = _CONV_ID
    saved_fm = FlowMessage.model_validate({"id": _FM_ID, "text": "hi"})

    # Every webhook notification starts by listing the instances to POST to.
    report_urls = MagicMock(return_value=[])
    monkeypatch.setattr("flow_sdk.discovery.notify._get_report_urls", report_urls)
    notified = AsyncMock()

    with (
        patch.object(FlowMessage, "get_one", new=AsyncMock(return_value=None)),
        patch.object(FlowMessage, "save", new=AsyncMock(return_value=saved_fm)),
        patch.object(Conversation, "get_one", new=AsyncMock(return_value=conv)),
        patch.object(Conversation, "notify_updated", new=notified),
        patch(
            "flow_sdk.app.actions.materialize_flow_message.advance_projection",
            new=AsyncMock(return_value=None),
        ),
    ):
        await materialize_flow_message(
            {"id": _FM_ID, "text": "hi"},
            conversation_id=_CONV_ID,
            someone_typeid=None,
        )

    report_urls.assert_not_called()
    notified.assert_awaited()


async def _materialize_capture_created_by(monkeypatch, tmp_path, payload):
    """Run materialize_flow_message for a remote payload and return the
    ``created_by`` the FlowMessage carried into save()."""
    monkeypatch.setattr(
        "flow_sdk.fs_store.record_paths.get_default_records_data_root",
        lambda: tmp_path,
    )
    canonical = default_jsonl_path(_CONV_ID)
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text("")

    conv = Conversation(context_entities=[f"task-{_TASK_ID}"])
    conv.id = _CONV_ID

    captured = {}

    async def _capture_save(self, *args, **kwargs):
        captured["created_by"] = self.created_by
        return self

    with (
        patch.object(FlowMessage, "get_one", new=AsyncMock(return_value=None)),
        patch.object(FlowMessage, "save", new=_capture_save),
        patch.object(Conversation, "get_one", new=AsyncMock(return_value=conv)),
        patch(
            "flow_sdk.app.actions.materialize_flow_message.advance_projection",
            new=AsyncMock(return_value=None),
        ),
    ):
        await materialize_flow_message(
            payload,
            conversation_id=_CONV_ID,
            someone_typeid=None,
            notify=False,
            remote=True,
        )
    return captured["created_by"]


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_remote_payload_without_created_by_stays_null(monkeypatch, tmp_path):
    """A hub-origin row is a pure reflection: when the wire carries no
    ``created_by`` it stays NULL — the receiver must NOT fabricate it from
    ``sender_id`` or the 'system' sentinel (and the reflection block stops the
    driver stamping the local recipient). Display resolves the author from the
    participant roster instead."""
    created_by = await _materialize_capture_created_by(
        monkeypatch, tmp_path,
        {"id": _FM_ID, "text": "hi", "sender_id": "remote-sender-id"},
    )
    assert created_by is None


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_remote_payload_preserves_hub_created_by_verbatim(monkeypatch, tmp_path):
    """When the hub DID stamp ``created_by`` (from the sender's auth token), it
    is carried through verbatim — never overwritten."""
    created_by = await _materialize_capture_created_by(
        monkeypatch, tmp_path,
        {"id": _FM_ID, "text": "hi", "sender_id": "remote-sender-id",
         "created_by": "hub-stamped-author"},
    )
    assert created_by == "hub-stamped-author"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_messages_added_one_by_one_project_what_a_full_rebuild_does():
    """Each arrival advances the projection by itself; the result is the full derivation's."""
    import uuid

    from flow_sdk.fs_store.operations.conversation import from_jsonl, project_pointers_to_entity
    from flow_sdk.fs_store.record_types import RecordType

    conv_id = str(uuid.uuid4())
    await Conversation(id=conv_id, title="t", remote=True).save()
    for i in range(5):
        await materialize_flow_message(
            {"id": str(uuid.uuid4()), "text": f"m{i}", "sender_id": "u", "sent_at": f"2026-12-03T10:00:0{i}+00:00"},
            conv_id, someone_typeid=None, notify=False, remote=True,
        )
    stepped = await Conversation.get_one({"id": conv_id})
    advanced = (stepped.message_ids, stepped.message_count, stepped.attachment_count, stepped.updated_date)

    # The full derivation rewrites the row only where it disagrees.
    rec = from_jsonl(default_jsonl_path(conv_id), parent_id="", record_id=conv_id, parent_type=RecordType.PROJECT)
    await project_pointers_to_entity(rec, notify=False)
    rebuilt = await Conversation.get_one({"id": conv_id})

    assert advanced == (rebuilt.message_ids, rebuilt.message_count, rebuilt.attachment_count, rebuilt.updated_date)
    assert rebuilt.message_count == 5


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_repeat_arrivals_skip_disk_sync_and_store_rewrite():
    """After the first pointer links the jsonl carrier, subsequent arrivals advance only the DB
    projection without re-running FSRecord.sync_to_db or Conversation.store."""
    import uuid

    from flow_sdk.fs_store.fs_record import FSRecord

    conv_id = str(uuid.uuid4())
    await Conversation(id=conv_id, title="t", remote=True).save()
    await materialize_flow_message(
        {"id": str(uuid.uuid4()), "text": "m0", "sender_id": "u", "sent_at": "2026-12-03T10:00:00+00:00"},
        conv_id,
        someone_typeid=None,
        notify=False,
        remote=True,
    )

    sync_calls = 0
    store_calls = 0
    orig_sync = FSRecord.sync_to_db
    orig_store = Conversation.store

    async def count_sync(self, *args, **kwargs):
        nonlocal sync_calls
        sync_calls += 1
        return await orig_sync(self, *args, **kwargs)

    async def count_store(self, *args, **kwargs):
        nonlocal store_calls
        store_calls += 1
        return await orig_store(self, *args, **kwargs)

    with (
        patch.object(FSRecord, "sync_to_db", new=count_sync),
        patch.object(Conversation, "store", new=count_store),
    ):
        for i in range(1, 5):
            await materialize_flow_message(
                {
                    "id": str(uuid.uuid4()),
                    "text": f"m{i}",
                    "sender_id": "u",
                    "sent_at": f"2026-12-03T10:00:0{i}+00:00",
                },
                conv_id,
                someone_typeid=None,
                notify=False,
                remote=True,
            )

    conv = await Conversation.get_one({"id": conv_id})
    assert conv is not None and conv.message_count == 5
    assert sync_calls == 0
    assert store_calls == 0



@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_concurrent_materialize_stays_on_fast_path_without_full_reprojection(monkeypatch):
    """Burst arrivals on one conversation serialize under conversation_row_lock so
    advance_projection stays on its O(1) fast path instead of triggering an N^2
    project_pointers_to_entity storm."""
    import asyncio
    import json
    import uuid

    from flow_sdk.fs_store.operations import conversation as conv_ops

    rebuilds = 0
    orig_project = conv_ops.project_pointers_to_entity

    async def _counting_project(*args, **kwargs):
        nonlocal rebuilds
        rebuilds += 1
        return await orig_project(*args, **kwargs)

    monkeypatch.setattr(conv_ops, "project_pointers_to_entity", _counting_project)

    conv_id = str(uuid.uuid4())
    await Conversation(id=conv_id, title="burst", remote=True, initiated_by="u").save()
    ids = [str(uuid.uuid4()) for _ in range(5)]

    await asyncio.gather(
        *(
            materialize_flow_message(
                {"id": fid, "text": f"m{i}", "sender_id": "u", "sent_at": "2026-12-03T10:00:00+00:00"},
                conv_id,
                someone_typeid=None,
                notify=False,
                remote=True,
            )
            for i, fid in enumerate(ids)
        )
    )

    conv = await Conversation.get_one({"id": conv_id})
    assert conv is not None
    stored_ids = {TypeId(p["typeid"]).id for p in json.loads(conv.message_ids or "[]")}
    assert stored_ids == set(ids)
    assert conv.message_count == len(ids)
    assert rebuilds == 0, f"expected 0 full re-projections, got {rebuilds}"

