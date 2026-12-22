"""A Conversation is who it is with: open one on a line (``DataSource.start``) and continue it
(``Conversation.send``) before anyone answers — addressed by ``Conversation.address``, not by whoever
wrote last. Over each channel's own ``Double``."""
from __future__ import annotations

import pytest

from flow_sdk.builtin.message_thread import MessageThread
from tests.unit._stream_inbox_matrix import double_for, make_cell

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30), pytest.mark.usefixtures("fresh_user_scope")]  # do not increase timeout without approval


@pytest.mark.parametrize("provider", ("whatsapp", "gmail"))
async def test_a_conversation_we_start_is_addressed_and_continued(provider, monkeypatch):
    with double_for(provider) as double:
        cell = await make_cell("user", provider, double, monkeypatch)
        try:
            before = len(double.sent())
            conversation = await cell.source.start(to=double.sender, body="Your order shipped.", subject="Order 42")
            assert conversation.address[0] == double.sender
            assert conversation.started_at is not None and conversation.ended_at is None
            assert str(conversation.channel_source_id) == str(cell.source.id)

            await conversation.send("It arrives tomorrow.")        # nobody has answered yet
            sent = double.sent()[before:]
            assert len(sent) == 2, sent
            threads = await MessageThread.get_all({"data_source_id": str(cell.source.id)})
            assert {str(t.conversation_id) for t in threads} == {str(conversation.id)}  # one conversation, not two
        finally:
            await cell.source.delete()
            await cell.agent.delete()


async def test_somebody_known_only_on_a_channel_gets_a_conversation_from_its_first_message(monkeypatch):
    """The New-conversation pick of a WhatsApp-only contact: the first message goes out through the channel's one
    source (``DataSource.start``) and the conversation it landed in is the answer."""
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.data_source import DataSource

    with double_for("whatsapp") as double:
        cell = await make_cell("user", "whatsapp", double, monkeypatch)
        try:
            # The session's DB is shared: earlier tests leave their own WhatsApp sources. This case is the channel
            # with ONE account (several are refused), so it starts from that.
            for other in await DataSource.get_all({"channel": cell.source.channel}) or []:
                if str(other.id) != str(cell.source.id):
                    await other.delete()
            before = len(double.sent())
            conversation = await Conversation.start_with_person(cell.source.channel, double.sender, "Hi from Flowpad")
            assert len(double.sent()) == before + 1
            assert conversation.address[0] == double.sender
            assert str(conversation.channel_source_id) == str(cell.source.id)
            with pytest.raises(ValueError):
                await Conversation.start_with_person("no-such-channel", double.sender, "Hi")
        finally:
            await cell.source.delete()
            await cell.agent.delete()
