"""The composer's draft: a whole message that only this machine holds, until Send moves the SAME
row into the conversation."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import AttachmentType, DeliveryStatus, FlowMessage
from flow_sdk.fs_store.record_paths import get_default_records_root
from flow_sdk.storage import get_entity_embedded_storage
from tests.api.test_add_message_prompt_entity import _make_conversation

pytestmark = pytest.mark.asyncio


async def _put(client, conv_id, data, files=None):
    resp = await client.post(f"/api/v1/graph/conversation/{conv_id}/draft", data=data, files=files)
    assert resp.json().get("status") == "SUCCESS", resp.text
    return resp.json()["data"]["draft"]


def _file_names(fm):
    return sorted(a.data.rsplit("/", 1)[-1] for a in fm.attachment or [] if a.attachment_type == AttachmentType.FILE)


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_draft_is_one_row_that_edits_in_place_and_leaves_no_trace_when_emptied(bootstrapped_client, user):
    client = bootstrapped_client
    conv_id = await _make_conversation(client)

    first = await _put(client, conv_id, {"text": "hel"}, files=[("files", ("a.txt", b"A", "text/plain"))])
    again = await _put(
        client, conv_id, {"text": "hello ", "file_names": '["a.txt"]', "task": "true"},
        files=[("files", ("b.txt", b"B", "text/plain"))],
    )
    assert again["id"] == first["id"]
    fm = await FlowMessage.find_composer_draft(conv_id)
    assert (fm.text, fm.is_draft, fm.draft_options.task, _file_names(fm)) == ("hello ", True, True, ["a.txt", "b.txt"])
    # Its own composer only: a thread's draft is another row.
    in_thread = await _put(client, conv_id, {"text": "aside", "thread_id": "t1"})
    assert in_thread["id"] != first["id"]

    # Not in the conversation: no pointer, no count, not among its messages, not owed to the hub.
    conv = await Conversation.get_one({"id": conv_id})
    assert conv.message_count == 0 and await conv.messages() == []
    assert not fm.owes_delivery and not fm.written_here

    kept = await _put(client, conv_id, {"text": "hello", "file_names": '["b.txt"]'})
    storage = get_entity_embedded_storage(fm.typeid)
    assert _file_names(await FlowMessage.get_one({"id": kept["id"]})) == ["b.txt"]
    assert not Path(storage.get_storage_path("data/a.txt")).exists()

    assert await _put(client, conv_id, {"text": "  "}) is None
    assert await FlowMessage.get_one({"id": first["id"]}) is None
    assert not Path(storage.get_storage_path("data/b.txt")).exists()
    assert not (get_default_records_root() / "flow_message" / first["id"]).exists()


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_send_moves_the_same_row_into_the_conversation(bootstrapped_client, user):
    client = bootstrapped_client
    conv_id = await _make_conversation(client)
    draft = await _put(client, conv_id, {"text": "ship it"}, files=[("files", ("a.txt", b"A", "text/plain"))])

    resp = await client.post(f"/api/v1/graph/flow_message/{draft['id']}/send-draft", json={})
    assert resp.json().get("status") == "SUCCESS", resp.text

    fm = await FlowMessage.get_one({"id": draft["id"]})
    assert not fm.is_draft and fm.draft_options is None and fm.written_here
    assert fm.delivery_status in (DeliveryStatus.PENDING_SEND.value, DeliveryStatus.CREATED.value, DeliveryStatus.SENT.value)
    assert _file_names(fm) == ["a.txt"]
    conv = await Conversation.get_one({"id": conv_id})
    assert [m.id for m in await conv.messages()] == [draft["id"]] and conv.message_count == 1
    assert await FlowMessage.find_composer_draft(conv_id) is None
    # Sent once: a second Send of the same row is refused.
    again = await client.post(f"/api/v1/graph/flow_message/{draft['id']}/send-draft", json={})
    assert again.json().get("status") != "SUCCESS"


def _call_prompts(fm):
    return [a for a in fm.attachment or [] if str(a.data).startswith("process_call-")]


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_draft_holds_the_message_and_its_prompt_and_sends_both(bootstrapped_client, user):
    client = bootstrapped_client
    conv_id = await _make_conversation(client)
    draft = await _put(client, conv_id, {"text": "try this", "call": "true", "call_prompt": "run npm ci"})
    fm = await FlowMessage.find_composer_draft(conv_id)
    assert (fm.text, fm.draft_options.call, fm.draft_options.call_prompt) == ("try this", True, "run npm ci")
    # The prompt alone is a draft worth keeping.
    assert (await _put(client, conv_id, {"text": "", "call": "true", "call_prompt": "run npm ci"}))["id"] == draft["id"]
    await _put(client, conv_id, {"text": "try this", "call": "true", "call_prompt": "run npm ci"})

    resp = await client.post(f"/api/v1/graph/flow_message/{draft['id']}/send-draft", json={"call": True})
    assert resp.json().get("status") == "SUCCESS", resp.text
    fm = await FlowMessage.get_one({"id": draft["id"]})
    assert fm.text == "try this" and len(_call_prompts(fm)) == 1 and "run npm ci" in fm.model_dump_json()


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_draft_stored_before_the_prompt_box_sends_its_text_as_the_prompt(bootstrapped_client, user):
    client = bootstrapped_client
    conv_id = await _make_conversation(client)
    draft = await _put(client, conv_id, {"text": "run npm ci", "call": "true"})
    fm = await FlowMessage.find_composer_draft(conv_id)
    fm.draft_options = fm.draft_options.model_copy(update={"call_prompt": None})
    await fm.save()

    resp = await client.post(f"/api/v1/graph/flow_message/{draft['id']}/send-draft", json={})
    assert resp.json().get("status") == "SUCCESS", resp.text
    fm = await FlowMessage.get_one({"id": draft["id"]})
    assert not fm.text and len(_call_prompts(fm)) == 1


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_drafted_session_prompt_is_sent_by_the_same_action(bootstrapped_client, user):
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession

    client = bootstrapped_client
    conv_id = await _make_conversation(client)
    resp = await client.post(
        f"/api/v1/graph/conversation/{conv_id}/add_message",
        json={"message": "", "prompt_text": "list the files", "is_draft": True},
    )
    fm_id = resp.json()["data"]["flow_message_id"]
    # A session's draft is not the composer's: typing in the composer never touches it.
    assert await FlowMessage.find_composer_draft(conv_id) is None

    sent = await client.post(f"/api/v1/graph/flow_message/{fm_id}/send-draft", json={})
    assert sent.json().get("status") == "SUCCESS", sent.text
    fm = await FlowMessage.get_one({"id": fm_id})
    assert not fm.is_draft and fm.written_here
    assert sum(1 for a in fm.attachment or [] if str(a.data) == f"remote_worker_session-{fm.remote_worker_session_id}") == 1
    assert (await RemoteWorkerSession.get_one({"id": fm.remote_worker_session_id})).status == "pending"
    assert [m.id for m in await (await Conversation.get_one({"id": conv_id})).messages()] == [fm_id]


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_private_message_is_read_here_only_until_it_is_shared(bootstrapped_client, user):
    from flow_sdk import stream_inbox

    client = bootstrapped_client
    conv_id = await _make_conversation(client)
    sent = await client.post(f"/api/v1/graph/conversation/{conv_id}/add_message", data={"text": "first"})
    assert sent.json().get("status") == "SUCCESS", sent.text
    resp = await client.post(f"/api/v1/graph/conversation/{conv_id}/add_message", data={"text": "for me", "private": "true"})
    assert resp.json().get("status") == "SUCCESS", resp.text
    note_id = resp.json()["data"]["id"]

    note = await FlowMessage.get_one({"id": note_id})
    assert note.is_private and not note.is_read and not note.owes_delivery
    # Nobody's typing, and not in the conversation -- but it is unread, for this machine's user.
    assert await FlowMessage.find_composer_draft(conv_id) is None
    conv = await Conversation.get_one({"id": conv_id})
    assert [m.id for m in await conv.messages()] == [sent.json()["data"]["id"]]
    await stream_inbox.recompute_unread("test")
    assert (await Conversation.get_one({"id": conv_id})).unread_count == 1
    # Typing in the composer leaves it alone.
    await _put(client, conv_id, {"text": "typing"})
    assert (await FlowMessage.get_one({"id": note_id})).text == "for me"

    shared = await client.post(f"/api/v1/graph/flow_message/{note_id}/send-draft", json={})
    assert shared.json().get("status") == "SUCCESS", shared.text
    note = await FlowMessage.get_one({"id": note_id})
    assert not note.is_private and not note.is_draft and note.written_here
    conv = await Conversation.get_one({"id": conv_id})
    assert [m.id for m in await conv.messages()][-1] == note_id  # the same row, appended last
    await stream_inbox.recompute_unread("test")
    assert (await Conversation.get_one({"id": conv_id})).unread_count == 0


@pytest.fixture
def hub_sends(monkeypatch):
    """Signed in with the hub's socket open: every message sent over it, answered as the hub answers."""
    from flow_sdk.app.actions import share_action
    from flow_sdk.cloud_client.hub_bridge import hub_ws_bridge
    from flow_sdk.cloud_client.ws_client import hub_ws_manager

    sent: list[str] = []

    async def add_message(*, conversation_id, text, flow_message_id, sender_name=None):
        sent.append(flow_message_id)
        # The hub announces the message as sent before it answers the send.
        row = await FlowMessage.get_one({"id": flow_message_id})
        row.delivery_status = DeliveryStatus.SENT.value
        await row.save(notify=False)
        # An hour behind this machine's clock: whose is newer must not decide whether the draft was sent.
        at = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        return {
            "data": {
                "id": flow_message_id,
                "text": text,
                "conversation_id": conversation_id,
                "delivery_status": DeliveryStatus.SENT.value,
                "created_date": at,
                "updated_date": at,
            }
        }

    monkeypatch.setattr(share_action, "add_message_gate", lambda _body: (None, False))
    monkeypatch.setattr(type(hub_ws_manager), "is_connected", property(lambda _self: True))
    monkeypatch.setattr(hub_ws_bridge, "is_hub_conversation", lambda _conv_id: True)
    monkeypatch.setattr(hub_ws_bridge, "add_message", add_message)
    return sent


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_text_draft_goes_over_the_socket_at_send_and_not_before(bootstrapped_client, user, hub_sends):
    client = bootstrapped_client
    conv_id = await _make_conversation(client)
    draft = await _put(client, conv_id, {"text": "ship"})
    await _put(client, conv_id, {"text": "ship it"})
    assert hub_sends == [] and await (await Conversation.get_one({"id": conv_id})).messages() == []

    resp = await client.post(f"/api/v1/graph/flow_message/{draft['id']}/send-draft", json={})
    assert resp.json().get("status") == "SUCCESS", resp.text

    assert hub_sends == [draft["id"]]
    fm = await FlowMessage.get_one({"id": draft["id"]})
    assert (fm.text, fm.delivery_status, fm.draft_options) == ("ship it", DeliveryStatus.SENT.value, None)
    assert fm.remote and fm.is_read and not fm.owes_delivery
    conv = await Conversation.get_one({"id": conv_id})
    assert [m.id for m in await conv.messages()] == [draft["id"]] and conv.message_count == 1
    assert await FlowMessage.find_composer_draft(conv_id) is None


@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_draft_with_a_file_or_behind_an_unsent_message_goes_the_full_way(bootstrapped_client, user, hub_sends):
    """The socket carries text alone, and would put a message ahead of an earlier one the hub does not have yet."""
    client = bootstrapped_client
    conv_id = await _make_conversation(client)
    for data, files in (({"text": "see this"}, [("files", ("a.txt", b"A", "text/plain"))]), ({"text": "and this"}, None)):
        draft = await _put(client, conv_id, data, files=files)
        resp = await client.post(f"/api/v1/graph/flow_message/{draft['id']}/send-draft", json={})
        assert resp.json().get("status") == "SUCCESS", resp.text
        assert (await FlowMessage.get_one({"id": draft["id"]})).owes_delivery

    assert hub_sends == []
