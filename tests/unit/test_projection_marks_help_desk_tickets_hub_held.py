"""A help-desk ticket the desk source copies here is the hub's conversation, and the row says so.

The desk source projects every queued ticket into a local conversation whose id is the hub's own. Left
unmarked (``remote`` False) the row reads as written on this machine, so the app takes the viewer for the
person who asked and a staff member is offered no pickup until a reply happens to flip it.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from flow_sdk.app.actions.flow_message_action import _hard_delete_local_conversation
from flow_sdk.builtin.conversation import Conversation, ConversationKind
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.schema.data_spec.channel_spec import ChannelTransport
from flow_sdk.stream_inbox import projection
from flow_sdk.stream_inbox.projection import conversation_of, project_source_item, reconcile_source

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


async def _queued_ticket() -> tuple[DataSource, SourceItem, str]:
    desk = str(uuid.uuid4())
    source = DataSource(
        name=f"desk {uuid.uuid4().hex[:8]}", provider="helpdesk", channel="helpdesk", config={"desk_project_id": desk}
    )
    await source.save()
    ticket, message = str(uuid.uuid4()), str(uuid.uuid4())
    item = SourceItem(
        kind="content.message.chat",
        provider="helpdesk",
        data_source_id=str(source.id),
        external_id=message,
        thread_key=f"{desk}:{ticket}",
        body="my printer is broken",
        occurred_at="2026-09-06T10:00:00+00:00",
        author_external_id="guest-1",
        author_display="Guest",
        conversation_id=ticket,
        message_id=message,
    )
    await item.save()
    return source, item, ticket


async def _agents_source(source: DataSource, **more) -> DataSource:
    """Another owner's source on the same desk."""
    from flow_sdk.fs_store.type_id import TypeId

    agent_source = DataSource(
        name=f"agent desk {uuid.uuid4().hex[:8]}",
        provider="helpdesk",
        channel="helpdesk",
        config=dict(source.config),
        owner=TypeId(f"agent-{uuid.uuid4()}"),
        **more,
    )
    await agent_source.save()
    return agent_source


async def _read(item: SourceItem, source: DataSource, *, arrives: bool = True, **changed) -> SourceItem:
    """The record as `source` reads it. `arrives` False: no arrival projects it, only a sweep can."""
    copy = SourceItem(**{**item.model_dump(exclude={"id"}), "data_source_id": str(source.id), **changed})
    await copy.save()
    if arrives:
        await project_source_item(copy, source=source, notify=False, announce=False)
    return copy


async def test_a_ticket_the_desk_source_projects_is_the_hubs_conversation(initialize_test_db) -> None:
    source, item, ticket = await _queued_ticket()

    await project_source_item(item, source=source, notify=False, announce=False)

    conversation = await Conversation.get_one({"id": ticket})
    assert conversation.kind == ConversationKind.HELPDESK.value
    assert conversation.remote is True


async def test_a_ticket_projected_before_the_mark_existed_is_marked_on_the_next_projection(initialize_test_db) -> None:
    source, item, ticket = await _queued_ticket()
    await project_source_item(item, source=source, notify=False, announce=False)
    conversation = await Conversation.get_one({"id": ticket})
    conversation.remote = False
    await conversation.save(notify=False)

    await project_source_item(item, source=source, notify=False, announce=False)

    assert (await Conversation.get_one({"id": ticket})).remote is True


async def test_a_channel_over_flowpads_own_conversations_never_claims_one(initialize_test_db) -> None:
    """A note a person writes in a ticket's team conversation is theirs: claimed by the internal agent's channel, the
    composer would post it through that agent."""
    from flow_sdk.builtin.data_driver import DataDriver

    await DataDriver.find("flow_conversation")
    source, item, _ticket = await _queued_ticket()
    team_source = DataSource(
        name=f"team {uuid.uuid4().hex[:8]}", provider="flow_conversation", config=dict(source.config)
    )
    await team_source.save()
    team = str(uuid.uuid4())
    note = SourceItem(
        **{
            **item.model_dump(exclude={"id", "data_source_id", "provider", "conversation_id", "message_id"}),
            "data_source_id": str(team_source.id),
            "provider": "flow_conversation",
            "conversation_id": team,
            "message_id": str(uuid.uuid4()),
            "external_id": str(uuid.uuid4()),
            "thread_key": team,
        }
    )
    await note.save()

    await project_source_item(note, source=team_source, notify=False, announce=False)

    conversation = await Conversation.get_one({"id": team})
    assert not conversation.channel_source_id and conversation.channel_spec.transport == ChannelTransport.FLOWPAD


async def test_each_owner_of_the_desk_gets_its_own_thread_for_a_shared_ticket_message(initialize_test_db) -> None:
    """A desk's two agents (and its staff) each own a source on the same desk: one hub message, one row, but a thread
    per owner -- the agent whose source placed it second must still find a conversation to answer in."""
    from flow_sdk.builtin.message_thread import MessageThread

    source, item, ticket = await _queued_ticket()
    await project_source_item(item, source=source, notify=False, announce=False)
    agent_source = await _agents_source(source)
    twin = await _read(item, agent_source, arrives=False)

    from flow_sdk.builtin.flow_message import FlowMessage

    placed = (await FlowMessage.get_by_id(item.message_id)).thread_id
    assert await reconcile_source(str(agent_source.id)) == 1, "the sweep gives the second owner its thread"
    assert await reconcile_source(str(agent_source.id)) == 0, "and is done: the shared row never names this item"
    for unplaced in (
        False,
        False,
        True,
    ):  # re-projections, a sweep's included, leave the shared row where it was placed
        answer = await project_source_item(
            twin, source=agent_source, notify=False, announce=False, known_unplaced=unplaced
        )
        assert answer is not None and answer[0] == item.message_id
    assert await conversation_of(twin, source=agent_source) == ticket

    owners = {str(t.owner) for t in await MessageThread.get_all({"conversation_id": ticket})}
    assert str(agent_source.owner) in owners and len(owners) == 2
    assert (await FlowMessage.get_by_id(item.message_id)).thread_id == placed

    await item.destroy()
    again = await _read(item, source, arrives=False)
    assert await reconcile_source(str(source.id)) == 1, "the first owner's record under a new id is not beside its own"
    assert (await FlowMessage.get_by_id(item.message_id)).source_item_id == str(again.id)


async def test_a_message_only_a_sweep_sees_still_names_its_writer_for_each_owner(initialize_test_db) -> None:
    """The user's own answer is nobody new for the user's source and a person for the agent's: the sweep projects the
    agent's copy once, although the row is the user's, and is done."""
    source, item, ticket = await _queued_ticket()
    source.account_identities = ["staff-1"]
    await source.save()
    agent_source = await _agents_source(source)
    await project_source_item(item, source=source, notify=False, announce=False)
    await _read(item, agent_source)
    message = str(uuid.uuid4())
    answer = {"author_external_id": "staff-1", "message_id": message, "external_id": message}
    await _read(item, source, **answer)
    await _read(item, agent_source, arrives=False, **answer)
    assert "staff-1" not in (await Conversation.get_one({"id": ticket})).address

    with patch.object(projection, "project_source_item", new=AsyncMock(side_effect=RuntimeError("database is locked"))):
        await reconcile_source(str(agent_source.id))
    assert await reconcile_source(str(agent_source.id)) == 0, "the next sweep tries again; nothing is newly placed"
    assert "staff-1" in (await Conversation.get_one({"id": ticket})).address
    with patch.object(projection, "project_source_item", new=AsyncMock()) as projected:
        assert await reconcile_source(str(agent_source.id)) == 0
    projected.assert_not_awaited()

    await _hard_delete_local_conversation(await Conversation.get_one({"id": ticket}))
    newer = str(uuid.uuid4())
    for reader in (source, agent_source):
        await _read(item, reader, message_id=newer, external_id=newer)
    for reader in (source, agent_source):
        await reconcile_source(str(reader.id))
    assert "staff-1" in (await Conversation.get_one({"id": ticket})).address, "a deleted ticket comes back whole"


async def test_a_sweep_names_a_new_thread_by_its_first_message_whoever_had_it_before(initialize_test_db) -> None:
    from flow_sdk.builtin.message_thread import MessageThread

    source, item, _ticket = await _queued_ticket()
    agent_source = await _agents_source(source, thread_timeout_seconds=60)
    await _read(item, agent_source)
    ids = [str(uuid.uuid4()) for _ in range(2)]
    first, second = (
        {"name": f"later {n}", "occurred_at": f"2026-09-06T11:00:0{n}+00:00", "message_id": i, "external_id": i}
        for n, i in enumerate(ids)
    )
    await _read(item, source, **first)
    for later in (first, second):
        await _read(item, agent_source, arrives=False, **later)

    assert await reconcile_source(str(agent_source.id)) == 1
    names = {thread.name for thread in await MessageThread.get_all({"owner": str(agent_source.owner)})}
    assert names == {"my printer is broken", "later 0"}
