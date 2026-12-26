"""Conversation actions: what a channel lets a person do to a WHOLE conversation (approve a pull
request, close a ticket), as its driver declares them (``Acting.actions``).

``act`` resolves a conversation to its channel source and its origin there and asks the driver,
which checks the action and records a message it wrote as ours (``DriverRuntime.act``). ``close`` ends a
conversation: the one verb that is the same on every channel, whatever ending means there.
"""

from __future__ import annotations

from typing import Optional

from flow_sdk.sources.errors import Unsupported
from flow_sdk.sources.values.origin import CloudOrigin


async def conversation_origin(conversation) -> CloudOrigin:
    """The conversation's origin on its channel source: its newest record there, keyed by the thread
    handle (the record's own key when it has none)."""
    from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

    source_id = str(conversation.channel_source_id or "")
    thread = await MessageThread.get_one({"conversation_id": str(conversation.id), "data_source_id": source_id})
    rows = (
        await SourceItem.get_all(
            {
                "match": {"data_source_id": source_id, "thread_key": thread.thread_key},
                "order_by": {"occurred_at": "desc"},
                "limit": 1,
            }
        )
        if thread is not None
        else []
    )
    if not rows or rows[0].origin is None:
        raise ValueError("this conversation did not come through a channel on this machine; there is nothing to act on")
    item = rows[0]
    return CloudOrigin(kind=item.origin.kind, namespace=item.origin.namespace, key=item.thread_key or item.origin.key)


async def act(conversation_id: str, action: str, text: str = "") -> Optional[str]:
    """Run the channel's ``action`` on conversation ``conversation_id``; answers the ``SourceItem`` id
    of the message it wrote (recorded as ours), or ``None`` when it wrote none."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.stream_inbox.reactions import channel_of_source  # noqa: PLC0415

    if not action:
        raise ValueError("an action is required")
    conversation = await Conversation.get_one({"id": conversation_id})
    if conversation is None:
        raise LookupError(f"no conversation {conversation_id}")
    source, driver = await channel_of_source(
        conversation.channel_source_id, conversation.channel_provider or "", what=f"conversation {conversation_id}"
    )
    return await driver.act(
        source, await conversation_origin(conversation), action, text, ended=conversation.ended_at is not None
    )


async def close(conversation, text: str = "") -> str:
    """``Conversation.close``: one way per kind of conversation."""
    from flow_sdk.builtin.conversation import ConversationKind  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.schema.data_spec.channel_spec import ChannelTransport  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import conversation_of_sent, end_conversation  # noqa: PLC0415

    channel, text = conversation.channel_spec, text.strip()
    if conversation.kind == ConversationKind.HELPDESK:
        if text:
            await conversation.send(text)
        ticket = await HubProxy.call("POST", conversation.type, conversation.id, "close", payload={}, strict=True)
        await conversation.mirror_from_hub(ticket)
        return str(ticket.get("status") or "")
    if channel.transport != ChannelTransport.SOURCE:
        # Settling a chat would leave the task in it open (2026-12-21).
        raise Unsupported(
            "nothing changed: this is a Flowpad chat, which nobody closes. A task in it is closed by its id: "
            "`flow task status done <task id>`."
        )
    endings = [a for a in channel.actions if a.ends]
    if len(endings) > 1:
        does = ", ".join(a.label for a in endings)
        raise Unsupported(f"nothing changed: {channel.title} ends by one of its own actions, in the app: {does}")
    if endings:
        if conversation.ended_at is not None:
            return "ended"
        await act(str(conversation.id), endings[0].id, text)
        return "ending"
    if text:
        # In the conversation before it ends, so that the channel's own copy, a moment later, is no new message.
        await conversation_of_sent(str(conversation.channel_source_id), await conversation.send(text))
    await end_conversation(str(conversation.id))
    return "ended"


__all__ = ["act", "close", "conversation_origin"]
