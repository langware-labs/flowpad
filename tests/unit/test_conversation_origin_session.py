"""A session that writes into a conversation (`flow conversation send/new/attach/reply`) is linked to it the way
a launch from the conversation is: the conversation marks it as its session, the session learns the message.
The session never rides the message itself — a message's shared context is what ships to the recipients."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions import notification_action as na
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.cli.commands import conversation_cmd
from flow_sdk.cli.commands._common import current_process_id
from flow_sdk.db.drivers.db_base_record import TypeId

PROC_ID = "11111111-aaaa-4bbb-9ccc-000000000050"
CONV_ID = "11111111-aaaa-4bbb-9ccc-000000000010"
MSG_ID = "11111111-aaaa-4bbb-9ccc-000000000070"


@pytest.fixture
def rows(monkeypatch):
    proc = AgenticProcess(id=PROC_ID)
    conv = Conversation(id=CONV_ID, title="c")
    saved: list[str] = []

    def loader(row):
        async def get_one(cls, query):  # noqa: ARG001
            return row if row is not None and query.get("id") == row.id else None

        return classmethod(get_one)

    async def save(self, *_a, **_k):
        saved.append(self.get_type())
        return self

    monkeypatch.setattr(AgenticProcess, "get_one", loader(proc))
    monkeypatch.setattr(Conversation, "get_one", loader(conv))
    monkeypatch.setattr(AgenticProcess, "save", save)
    monkeypatch.setattr(Conversation, "save", save)
    return proc, conv, saved


async def test_links_the_session_both_ways_and_marks_it(rows):
    proc, conv, _ = rows
    await na.link_origin_session(CONV_ID, MSG_ID, PROC_ID, None)
    msg = TypeId(type="flow_message", id=MSG_ID)
    assert msg in proc.shared_context_entities
    # Marked as sent, not as a message the session was started on (no chip on it).
    assert proc.shared_context_entity_data[str(msg)] == {**na.SENT_ROLE, "context_via": "dynamic"}
    tid = TypeId(type="agentic_process", id=PROC_ID)
    assert tid in conv.shared_context_entities
    assert conv.shared_context_entity_data[str(tid)] == {**na.SESSION_ROLE, "context_via": "dynamic"}


async def test_a_task_the_message_carries_is_linked_to_the_session(rows):
    proc, _, _ = rows
    task = TypeId("task-11111111-aaaa-4bbb-9ccc-000000000090")
    await na.link_origin_session(CONV_ID, MSG_ID, PROC_ID, None, tasks=[task])
    assert proc.shared_context_entities == [TypeId(type="flow_message", id=MSG_ID), task]


async def test_a_channel_reply_links_only_the_conversation(rows):
    proc, conv, _ = rows
    await na.link_origin_session(CONV_ID, None, PROC_ID, None)
    assert proc.shared_context_entities == []
    assert TypeId(type="agentic_process", id=PROC_ID) in conv.shared_context_entities


async def test_a_second_message_saves_only_what_changed(rows):
    _, _, saved = rows
    await na.link_origin_session(CONV_ID, MSG_ID, PROC_ID, None)
    saved.clear()
    await na.link_origin_session(CONV_ID, "11111111-aaaa-4bbb-9ccc-000000000071", PROC_ID, None)
    assert saved == ["agentic_process"]


async def test_an_unknown_session_links_nothing(rows):
    _, conv, saved = rows
    await na.link_origin_session(CONV_ID, MSG_ID, "11111111-aaaa-4bbb-9ccc-000000000099", None)
    assert conv.shared_context_entities == [] and saved == []


@pytest.fixture
async def send(owner):
    """``send(minute, ...)``: a session opens a conversation at that minute and writes its first message."""
    session, other = [await AgenticProcess(name="s", pty_mode=False, visible=False).save() for _ in range(2)]
    subject, start = f"Study {mint_uuid()}", datetime.now(timezone.utc) - timedelta(hours=1)

    async def send(minute, *, title=subject, by_other=False, **fields):
        conv = Conversation(id=mint_uuid(), title=title, created_date=start + timedelta(minutes=minute), **fields)
        await conv.save(owner)
        await na.link_origin_session(conv.id, mint_uuid(), (other if by_other else session).id, owner)
        return conv.id

    return send


async def _parent(conversation_id):
    return (await Conversation.get_by_id(conversation_id)).parent_conversation_id


async def test_one_title_sent_by_one_session_is_one_group_under_the_first(send):
    second, first, third = await send(1), await send(0), await send(2)   # linked out of order, as parallel sends are
    assert [await _parent(c) for c in (first, second, third)] == [None, first, first]
    assert (await Conversation.get_by_id(third)).filing.by == "session"


async def test_what_was_not_sent_together_stays_apart(send):
    await send(0)
    people = {"title": "Dana Levy", "members": [{"name": "Dana Levy", "user_id": mint_uuid()}]}
    await send(1, **people)
    apart = [
        await send(2, title="Another subject"),
        await send(3, by_other=True),
        await send(4, **people),   # the title is only who it is with
        await send(5, message_count=3),   # written into, not opened, by the session
    ]
    assert [await _parent(c) for c in apart] == [None] * len(apart)


async def test_one_ungrouped_by_hand_is_not_grouped_again_by_the_next_send(send, owner):
    first, second = await send(0), await send(1)
    await (await Conversation.get_by_id(second)).set_stream_inbox_parent(None, owner)
    third = await send(2)
    assert [await _parent(c) for c in (second, third)] == [None, first]


def test_the_cli_names_its_session_only_inside_one(monkeypatch):
    monkeypatch.delenv("FLOWPAD_EXECUTION_SCOPE", raising=False)
    assert current_process_id() is None
    assert conversation_cmd._origin_session() == {}
    monkeypatch.setenv("FLOWPAD_EXECUTION_SCOPE", json.dumps([{"type": "agentic_process", "id": PROC_ID}]))
    assert conversation_cmd._origin_session() == {"origin_process": PROC_ID}
    monkeypatch.setenv("FLOWPAD_EXECUTION_SCOPE", json.dumps([f"agentic_process-{PROC_ID}"]))
    assert current_process_id() == PROC_ID


def test_machine_help_uses_the_local_outbox_and_waits_in_its_session(monkeypatch):
    sent = {}
    monkeypatch.setattr("flow_sdk.cli.app_config.graph_principal", lambda: {"support": {"desk_id": "course"}})
    monkeypatch.setattr(conversation_cmd, "_discover_port", lambda: 8001)
    monkeypatch.setattr(conversation_cmd, "_current_process_id", lambda: PROC_ID)
    monkeypatch.setattr(conversation_cmd, "_post_json", lambda url, body: sent.update(url=url, body=body))
    monkeypatch.setattr(conversation_cmd, "_ok", lambda _: None)
    conversation_cmd.ask_for_help("Help", on_reply="Read the reply")
    assert sent["url"].endswith("/graph/ask-for-help")
    assert sent["body"] == {
        "text": "Help",
        "recipients": [{"kind": "desk", "desk_project_id": "course"}],
        "diagnose": False,
        "origin_process": PROC_ID,
        "on_reply": "Read the reply",
    }
