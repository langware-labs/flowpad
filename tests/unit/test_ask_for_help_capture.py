"""``ask-for-help`` writes the request HERE first — whatever the hub, the network or sign-in say.

The hub hop is the one seam replaced (``Conversation.deliver``); capture is the real action.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from flow_sdk.app.actions import ask_for_help_action as afh
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.task import Task
from flow_sdk.db.drivers.query import QueryFilter
from flow_sdk.server.routes.bootstrap import get_or_create_local_user

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


@pytest.fixture(autouse=True)
def task_storage(tmp_path):
    """Somewhere for a task's folder to live — the server gives a request one."""
    from flow_sdk.request_context import methods as ctx
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver

    ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    yield
    ctx.set_default_test_storage_fallback(None)


async def _ask(body: dict):
    someone = (await get_or_create_local_user()).typeid
    request = SimpleNamespace(someone_typeid=someone, get_post_data=AsyncMock(return_value=body))
    with (
        patch.object(afh, "get_current_request_info", return_value=request),
        patch.object(Conversation, "deliver", AsyncMock()),  # the hub is elsewhere's concern
        patch.object(Conversation, "kick_delivery", lambda *_a, **_k: None),
    ):
        return await afh.ask_for_help()


async def _messages(conv_id: str) -> list[FlowMessage]:
    return await FlowMessage.get_all(QueryFilter(match={"conversation_id": conv_id}))


async def test_asking_a_person_writes_the_task_the_conversation_and_the_message():
    conv_id = str(uuid.uuid4())
    body = {"conversation_id": conv_id, "recipient": {"kind": "person", "email": "dana@x.test"}, "text": "help me ship"}

    response = await _ask(body)

    assert response.data["conversation_id"] == conv_id
    task = await Task.get_one({"id": response.data["task_id"]})
    assert task.conversation_id == conv_id and task.assignee == "dana@x.test" and task.kind == "vibe"
    conv = await Conversation.get_one({"id": conv_id})
    assert conv.awaits_hub, "captured for the hub, not there yet"
    assert [m.text for m in await _messages(conv_id)] == ["help me ship\n\nDiagnosis: on its way"]


def test_the_last_line_of_a_request_says_whether_a_diagnosis_is_coming():
    assert afh.diagnosis_line(diagnosing=True, attached=False) == "Diagnosis: on its way"
    assert afh.diagnosis_line(diagnosing=False, attached=True) == "Diagnosis: attached"
    assert afh.diagnosis_line(diagnosing=False, attached=False) == "Diagnosis: not requested"


@pytest.mark.parametrize(
    "line, carries, landed, mine, expected",
    [
        ("not requested", False, False, False, ("not_requested", "")),
        ("This is a Flowpad bug.", True, False, False, ("on_its_way", "")),
        ("This is a Flowpad bug.", True, True, False, ("failed", "")),  # the file landed and cannot be read
        ("This is a Flowpad bug.", False, False, False, ("ready", "This is a Flowpad bug.")),  # details not shared
        ("could not run. You can still report it.", False, False, False, ("failed", "")),
        ("on its way", False, False, False, ("on_its_way", "")),
        ("on its way", False, False, True, ("failed", "")),  # written by an earlier run of the app, which quit
    ],
)
def test_a_request_says_whether_its_diagnosis_is_here_coming_or_never(line, carries, landed, mine, expected):
    request = SimpleNamespace(
        kind="help_request",
        text=f"it broke\n\nDiagnosis: {line}",
        attachment=[SimpleNamespace(data=f"data/{afh.DIAGNOSIS_FILE}")] if carries else [],
        is_body_downloaded=lambda: landed,
        written_here=mine,
        conversation_id="c1",
        created_date=datetime.fromtimestamp(afh._STARTED - 60, UTC),
    )
    assert afh._availability([request], request, None, diagnosing=False) == expected
    assert afh._availability([request], request, None, diagnosing=True) == ("on_its_way", "")


async def test_the_same_request_sent_again_writes_nothing_new():
    body = {
        "conversation_id": str(uuid.uuid4()),
        "recipient": {"kind": "person", "email": "dana@x.test"},
        "text": "again",
    }

    first, again = await _ask(body), await _ask(body)

    assert (first.data["task_id"], first.data["message_id"]) == (again.data["task_id"], again.data["message_id"])
    assert len(await _messages(body["conversation_id"])) == 1


async def test_a_desk_ask_with_no_desk_known_yet_is_kept_for_delivery():
    with patch("flow_sdk.app.actions.flow_message_action._last_known_desk", return_value=None):
        response = await _ask({"recipient": {"kind": "desk"}, "text": "offline on a fresh install"})

    conv = await Conversation.get_one({"id": response.data["conversation_id"]})
    assert conv.kind == "helpdesk" and conv.remote_project_id is None and conv.awaits_hub


async def test_a_person_needs_an_address():
    response = await _ask({"recipient": {"kind": "person"}, "text": "to whom?"})
    assert response.status_code == 400


async def test_a_conversation_already_on_the_hub_is_never_opened_again():
    """A stale copy can bring ``awaits_hub`` back after stage 0 finished (``remote`` is set). Opening again
    re-shares with people who already joined -- the hub answers "User has already accepted" and every later
    message is held back. Delivery clears the flag instead and sends what is owed."""
    someone = (await get_or_create_local_user()).typeid
    conv = Conversation(title="already there", members=[{"email": "dana@x.test"}])
    conv.awaits_hub = True
    conv.remote = True
    conv = await conv.save(someone)

    with patch.object(afh, "open_on_hub", AsyncMock()) as opened:
        await conv.deliver(bodies=False)

    opened.assert_not_awaited()
    assert not (await Conversation.get_one({"id": conv.id})).awaits_hub


async def test_machine_uses_only_its_configured_desk_and_safe_context(monkeypatch):
    import json

    graph = {
        "typeid": f"context_graph-{uuid.uuid4()}",
        "support": {
            "desk_id": str(uuid.uuid4()),
            "node_id": str(uuid.uuid4()),
            "provider": "local",
            "extra": "private",
        },
    }
    monkeypatch.setattr(afh, "graph_principal", lambda: graph)
    body = {"text": "Help", "recipient": {"kind": "desk"}, "conversation_id": str(uuid.uuid4())}
    for bad in ({"kind": "person", "email": "dana@x.test"}, {"kind": "desk", "desk_project_id": str(uuid.uuid4())}):
        assert (await _ask({**body, "recipient": bad})).status_code == 403
    assert not await _messages(body["conversation_id"])
    context = await afh.capture_context(afh._parse_request(body))
    assert list(context) == ["machine.value.json"]
    assert json.loads(context["machine.value.json"]) == {"node_id": graph["support"]["node_id"], "provider": "local"}
    assert not await afh.capture_context(afh._parse_request({**body, "left_out": ["machine.value.json"]}))
    reply = await _ask(body)
    conv = await Conversation.get_one({"id": reply.data["conversation_id"]})
    assert conv.initiated_by == graph["typeid"] and conv.remote_project_id == graph["support"]["desk_id"]
    graph["typeid"] = f"context_graph-{uuid.uuid4()}"
    assert (await _ask(body)).status_code == 403
    with (
        patch("flow_sdk.cli.app_config.graph_principal", return_value=graph),
        patch.object(Conversation, "_stage_zero", AsyncMock()) as deliver,
    ):
        await conv.deliver()
    deliver.assert_not_awaited()
    graph["support"] = None
    assert (await _ask(body)).status_code == 403


async def test_only_the_desks_incoming_answer_can_resume_a_graph():
    from flow_sdk.builtin.reply_callbacks import _answers

    asked = FlowMessage(
        id=str(uuid.uuid4()), text="Help", sender_id=f"context_graph-{uuid.uuid4()}", conversation_id=str(uuid.uuid4())
    )
    answer = FlowMessage(
        id=str(uuid.uuid4()),
        text="Reply",
        sender_id=str(uuid.uuid4()),
        conversation_id=asked.conversation_id,
        desk_reply=True,
        remote=True,
    )
    assert _answers(asked, answer, set())
    for change in (
        {"sender_id": asked.sender_id},
        {"remote": False},
        {"outbound": True},
        {"desk_reply": False},
        {"conversation_id": str(uuid.uuid4())},
        {"reply_to_id": str(uuid.uuid4())},
    ):
        assert not _answers(asked, answer.model_copy(update=change), set())
    assert not _answers(asked, answer, {answer.id})


async def test_graph_echo_only_materializes_complete_own_messages(monkeypatch):
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.cloud_client.hub_bridge import HubWsBridge

    sender = f"context_graph-{mint_uuid()}"
    monkeypatch.setattr("flow_sdk.cli.app_config.graph_principal", lambda: {"typeid": sender})
    conv = await Conversation(id=mint_uuid(), kind="helpdesk", initiated_by=sender, remote=True).save()
    bridge = HubWsBridge()
    message = {"id": mint_uuid(), "sender_id": sender, "text": "Still waiting", "conversation_id": conv.id}

    async def update(data):
        await bridge._handle_flow_message_op("update", message["id"], data, conv.id)

    await update({"id": message["id"], "delivery_status": "sent"})
    await update({**message, "sender_id": mint_uuid()})
    assert not await _messages(conv.id)
    await update(message)
    await update({**message, "text": "stale"})
    assert [(m.id, m.text) for m in await _messages(conv.id)] == [(message["id"], message["text"])]


@pytest.mark.parametrize("match", ["confirmed", "wrong_id", "wrong_sender", "absent"])
async def test_lost_open_response_requires_the_original_message(monkeypatch, match):
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    desk = mint_uuid()
    sender = f"context_graph-{mint_uuid()}"
    graph = {"typeid": sender, "support": {"desk_id": desk}}
    monkeypatch.setattr(afh, "graph_principal", lambda: graph)
    conv = Conversation(id=mint_uuid(), kind="helpdesk", initiated_by=sender, remote_project_id=desk)
    opening = FlowMessage(id=mint_uuid(), text="Help", sender_id=sender, conversation_id=conv.id)
    row = {
        "id": mint_uuid() if match == "wrong_id" else opening.id,
        "sender_id": mint_uuid() if match == "wrong_sender" else sender,
    }
    call = AsyncMock(side_effect=[HubError(0, "lost response"), [] if match == "absent" else [row]])
    with (
        patch(
            "flow_sdk.cloud_client.transport.hub_http.get_info",
            AsyncMock(return_value={"capabilities": [afh.IDEMPOTENT_TICKETS]}),
        ),
        patch.object(HubProxy, "call", call),
    ):
        if match == "confirmed":
            assert await afh._open_ticket(conv, opening) is None
        else:
            with pytest.raises(HubError, match="lost response"):
                await afh._open_ticket(conv, opening)
    assert [c.args[0] for c in call.await_args_list] == ["POST", "GET"]
    assert call.await_args_list[-1].args[2:] == (conv.id, "messages")


async def test_queued_flush_rechecks_opening_after_acquiring_delivery_lock():
    response = await _ask({"recipient": {"kind": "desk"}, "text": "Keep my attachment"})
    conv = await Conversation.get_one({"id": response.data["conversation_id"]})
    waiting = conv.model_copy()
    assert waiting.awaits_hub and not waiting.remote
    conv.remote = True
    conv.awaits_hub = False
    await conv.save()

    with patch.object(Conversation, "_open_on_hub", AsyncMock()) as opened:
        await waiting.open_on_hub_only()
    opened.assert_not_awaited()
    assert waiting.remote and not waiting.awaits_hub
