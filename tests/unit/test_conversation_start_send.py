"""A Conversation is who it is with: open one on a line (``DataSource.start``) and continue it
(``Conversation.send``) before anyone answers — addressed by ``Conversation.address``, not by whoever
wrote last. Over each channel's own ``Double``."""
from __future__ import annotations

import pytest

from flow_sdk.builtin.message_thread import MessageThread
from tests.unit._stream_inbox_matrix import double_for, make_cell

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30), pytest.mark.usefixtures("fresh_user_scope")]  # do not increase timeout without approval


@pytest.mark.parametrize("provider", ("whatsapp", "gmail", "slack"))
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


async def test_a_channel_with_two_accounts_writes_from_the_named_one(monkeypatch):
    """Without a name two accounts are refused; ``source_id`` says which, and an email carries its subject."""
    from flow_sdk.builtin.conversation import Conversation

    with double_for("gmail") as double, double_for("gmail") as other:
        mine = await make_cell("user", "gmail", double, monkeypatch)
        twin = await make_cell("agent", "gmail", other, monkeypatch)
        try:
            channel = mine.source.channel
            with pytest.raises(ValueError, match="several accounts"):
                await Conversation.start_with_person(channel, double.sender, "Hi")
            conversation = await Conversation.start_with_person(
                channel, double.sender, "Hi", source_id=str(mine.source.id), subject="Lunch")
            assert str(conversation.channel_source_id) == str(mine.source.id)
            assert conversation.title == "Lunch"
            assert len(double.sent()) == 1 and not other.sent()
        finally:
            for cell in (mine, twin):
                await cell.source.delete()
                await cell.agent.delete()


@pytest.mark.parametrize("provider, reaches", [
    ("gmail", "email"), ("outlook", "email"), ("slack", "address"), ("whatsapp", "address"), ("agent", "address"),
    ("helpdesk", ""), ("github_pr", ""), ("teams", ""), ("flow_whatsapp", ""), ("voice_phone", ""), ("rss", ""),
])
async def test_a_driver_says_who_it_can_write_to_first(provider, reaches):
    """What New conversation offers: a channel that needs a ticket, a PR or a team channel writes to nobody first."""
    from flow_sdk.builtin.data_driver import DataDriver

    assert (await DataDriver.get(provider)).starts_with == reaches
