"""Adding a person to a conversation is the channel's own act (``ChannelSpec.people``): on email the
person joins the conversation's people and the next reply copies them; a channel that cannot refuses."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.message_thread import MessageThread
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.ingest import IngestMode, SourceItemSpec, ingest_items
from flow_sdk.stream_inbox.conversation_people import reply_people
from flow_sdk.stream_inbox.outbound import ReplyTarget, resolve_reply_target, send_to
from flow_sdk.stream_inbox.projection import project_source_item

pytestmark = pytest.mark.usefixtures("fresh_user_scope")


async def _conversation(provider: str, author: str, config: dict) -> tuple[Conversation, DataSource]:
    """A conversation projected from one inbound message on ``provider``."""
    tag = uuid.uuid4().hex[:8]
    src = DataSource(provider=provider, channel=provider, account_key=f"A-{tag}", name=f"Source {tag}", config=config)
    await src.save()
    spec = SourceItemSpec(
        data_source_id=str(src.id), provider=provider, kind="content.message.email" if provider == "gmail" else "content.message.chat",
        external_id=f"<m-{tag}@x>", body="hi", thread_key=f"th-{tag}", author_external_id=author,
    )
    report = await ingest_items([spec], mode=IngestMode.for_run(item_count=10_000))
    row = await SourceItem.get_one({"id": report.outcomes[0].entity_id})
    _, thread_id = await project_source_item(row, source=src, announce=False)
    thread = await MessageThread.get_one({"id": thread_id})
    return await Conversation.get_one({"id": thread.conversation_id}), src


class _Driver:
    """Stands where the loaded driver does in a ``ReplyTarget``: keeps what ``send`` was called with."""

    def __init__(self, provider: str):
        from flow_sdk.builtin.data_driver import DataDriver

        self.cls, self.sent = DataDriver.loaded(provider).cls, []

    async def send(self, _source, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(external_id="<out@x>")


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_person_added_to_an_email_conversation_is_copied_on_the_next_reply():
    conversation, src = await _conversation("gmail", "amit@example.com", {"address": "me@example.com"})
    assert conversation.address == ["amit@example.com"]

    new = await conversation.add_people([{"address": "Dana@example.com", "name": "Dana"}, "amit@example.com"])

    stored = await Conversation.get_one({"id": conversation.id})
    assert [p.address for p in new] == ["Dana@example.com"]
    assert stored.address == ["amit@example.com", "Dana@example.com"]
    assert [(p.address, p.name) for p in stored.participants][-1:] == [("Dana@example.com", "Dana")]

    driver = _Driver("gmail")
    target = ReplyTarget(driver=driver, source=src, channel="gmail", to="amit@example.com", thread_key="t", subject="s", in_reply_to="<m@x>")
    await send_to(str(conversation.id), target, "hello")
    # The author is the To line, never copied too.
    assert driver.sent[0]["cc"] == "Dana@example.com"

    await stored.remove_people(["dana@example.com"])
    await send_to(str(conversation.id), target, "again")
    assert "cc" not in driver.sent[1]
    with pytest.raises(ValueError, match="last person stays"):
        await (await Conversation.get_one({"id": conversation.id})).remove_people(["amit@example.com"])


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_channel_that_keeps_its_own_people_refuses_and_says_where():
    conversation, src = await _conversation("slack", "U1", {"channel": "C0123456789"})
    with pytest.raises(ValueError, match="people are added in Slack, not here"):
        await conversation.add_people(["U2"])
    driver = _Driver("slack")
    target = ReplyTarget(driver=driver, source=src, channel="slack", to="C0123456789", thread_key="t", subject="", in_reply_to="")
    await send_to(str(conversation.id), target, "hello")
    assert "cc" not in driver.sent[0]


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_the_person_the_next_reply_answers_cannot_be_removed():
    conversation, _ = await _conversation("gmail", "amit@example.com", {"address": "me@example.com"})
    await conversation.add_people(["dana@example.com"])

    refused = None
    try:
        await conversation.remove_people(["Amit@example.com"])
    except ValueError as exc:
        refused = str(exc)

    # Whoever the next reply is addressed to is still one of the conversation's people.
    stored = await Conversation.get_one({"id": conversation.id})
    target = await resolve_reply_target(str(conversation.id))
    assert target.to in stored.address
    assert refused == "the next reply goes to amit@example.com: they cannot be removed"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_conversation_that_cannot_be_replied_to_still_lets_a_person_go():
    conversation, src = await _conversation("gmail", "amit@example.com", {"address": "me@example.com"})
    await conversation.add_people(["dana@example.com"])
    await src.delete()

    await conversation.remove_people(["amit@example.com"])
    assert (await Conversation.get_one({"id": conversation.id})).address == ["dana@example.com"]
    with pytest.raises(ValueError, match="last person stays"):
        await conversation.remove_people(["dana@example.com"])


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_the_address_line_says_who_the_reply_goes_to_and_follows_the_message_it_answers():
    conversation, src = await _conversation("gmail", "amit@example.com", {"address": "me@example.com"})
    first = (await conversation.messages())[-1]
    await conversation.add_people(["dana@example.com"])
    assert await reply_people(conversation) == {"to": "amit@example.com", "cc": ["dana@example.com"]}

    # Dana writes in the same thread: the next reply is hers, and answering Amit's mail is still his.
    item = await SourceItem.get_one({"id": first.origin_local.source_item_id})
    spec = SourceItemSpec(
        data_source_id=str(src.id), provider="gmail", kind="content.message.email", external_id=f"<{uuid.uuid4().hex}@x>",
        body="me too", thread_key=item.thread_key, author_external_id="dana@example.com",
    )
    report = await ingest_items([spec], mode=IngestMode.for_run(item_count=10_000))
    await project_source_item(await SourceItem.get_one({"id": report.outcomes[0].entity_id}), source=src, announce=False)

    conversation = await Conversation.get_one({"id": conversation.id})
    assert await reply_people(conversation) == {"to": "dana@example.com", "cc": ["amit@example.com"]}
    assert await reply_people(conversation, str(first.id)) == {"to": "amit@example.com", "cc": ["dana@example.com"]}

    await src.delete()
    assert await reply_people(conversation) == {"to": "", "cc": []}
