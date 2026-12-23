"""An agent's automatic answer reaches the people its conversation is with, as a person's reply does: on
email the added person is copied; a channel whose people are not its recipients is sent no Cc at all."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

import flow_sdk.builtin.agent_serve as agent_serve
from flow_sdk.blocks.delivery import Delivered
from flow_sdk.builtin.agent_serve import TurnEngine, answer
from flow_sdk.builtin.consumer_position import ConsumerPosition
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.message_thread import MessageThread
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.ingest import IngestMode, SourceItemSpec, ingest_items
from flow_sdk.ingest.driver_runtime import DriverRuntime, SendOutcome
from flow_sdk.schema.data_spec.agent_spec import AgentReplyMode
from flow_sdk.stream_inbox.projection import project_source_item

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.timeout(30),  # do not increase timeout without approval
    pytest.mark.usefixtures("fresh_user_scope"),
]


@pytest.fixture
def sent(monkeypatch) -> list[dict]:
    """What reached the driver's send: the last step before the provider."""
    calls: list[dict] = []

    async def send(_driver, _row, **kwargs):
        calls.append(kwargs)
        return SendOutcome(external_id=f"<out-{len(calls)}@x>", recorded=True)

    monkeypatch.setattr(DriverRuntime, "send", send)
    return calls


async def _arrival(provider: str, author: str, config: dict) -> tuple[Delivered, DataSource, Conversation]:
    """One inbound message, projected, as the serve loop hands it out."""
    tag = uuid.uuid4().hex[:8]
    source = DataSource(
        provider=provider, channel=provider, account_key=f"A-{tag}", name=f"Source {tag}", config=config, status="active"
    )
    source.open_to_all = True
    await source.save()
    spec = SourceItemSpec(
        data_source_id=str(source.id), provider=provider, external_id=f"<m-{tag}@x>", body="hi", thread_key=f"th-{tag}",
        kind="content.message.email" if provider == "gmail" else "content.message.chat", author_external_id=author,
    )
    report = await ingest_items([spec], mode=IngestMode.for_run(item_count=10_000))
    row = await SourceItem.get_one({"id": report.outcomes[0].entity_id})
    _, thread_id = await project_source_item(row, source=source, announce=False)
    thread = await MessageThread.get_one({"id": thread_id})
    position = await ConsumerPosition.ensure_for(f"w-{tag}", str(source.id))
    message = Delivered(
        SourceItemSpec.model_validate({k: getattr(row, k) for k in SourceItemSpec.model_fields}),
        position=position, row=row, source_id=str(source.id),
    )
    return message, source, await Conversation.get_one({"id": thread.conversation_id})


def _engine(monkeypatch, *, ok: bool = True, reply_mode=AgentReplyMode.ALWAYS) -> TurnEngine:
    """The engine with its worker's turn scripted; everything around the turn is the real loop."""
    engine = TurnEngine(SimpleNamespace(name="billing", id="1", reply_mode=reply_mode), None)

    async def run(_turn, *, process=None):
        return SimpleNamespace(ok=ok, text="On it." if ok else "", detail="" if ok else "boom", timed_out=False)

    monkeypatch.setattr(engine, "run", run)
    return engine


async def test_an_agents_answer_copies_the_person_added_to_the_email_conversation(monkeypatch, sent):
    message, source, conversation = await _arrival("gmail", "amit@example.com", {"address": "me@example.com"})
    await conversation.add_people(["dana@example.com"])

    assert await answer(_engine(monkeypatch), message, source=source) is True

    assert (sent[0]["to"], sent[0].get("cc")) == ("amit@example.com", "dana@example.com")


async def test_with_nobody_else_there_is_no_cc(monkeypatch, sent):
    message, source, _ = await _arrival("gmail", "amit@example.com", {"address": "me@example.com"})
    assert await answer(_engine(monkeypatch), message, source=source) is True
    assert sent[0]["to"] == "amit@example.com" and "cc" not in sent[0]


async def test_a_channel_that_carries_no_cc_is_never_handed_one(monkeypatch, sent):
    message, source, conversation = await _arrival("slack", "U1", {"channel": "C0123456789"})
    conversation.address = [*(conversation.address or []), "U2"]
    await conversation.save()
    assert await answer(_engine(monkeypatch), message, source=source) is True
    assert len(sent) == 1 and "cc" not in sent[0]


async def test_an_agent_that_may_not_speak_still_sends_nothing(monkeypatch, sent):
    message, source, conversation = await _arrival("gmail", "amit@example.com", {"address": "me@example.com"})
    await conversation.add_people(["dana@example.com"])

    async def silent(*_):
        return False

    monkeypatch.setattr(agent_serve, "may_speak", silent)
    assert await answer(_engine(monkeypatch), message, source=source) is True
    assert sent == []


async def test_answering_one_item_of_a_source_copies_them_too(sent):
    message, source, conversation = await _arrival("gmail", "amit@example.com", {"address": "me@example.com"})
    await conversation.add_people(["dana@example.com"])
    await source.reply_to_item(str(message._row.id), "On it.")
    assert (sent[0]["to"], sent[0].get("cc")) == ("amit@example.com", "dana@example.com")


async def test_the_cannot_answer_notice_goes_to_the_writer_alone(monkeypatch, sent):
    message, source, conversation = await _arrival("gmail", "amit@example.com", {"address": "me@example.com"})
    await conversation.add_people(["dana@example.com"])

    async def save():
        pass

    engine = _engine(monkeypatch)
    process = SimpleNamespace(context_data={}, save=save)
    await agent_serve._hold_failed(engine, message, source, "s", "k", SimpleNamespace(detail="boom"), process)
    assert sent[0]["to"] == "amit@example.com" and "cc" not in sent[0]


async def test_every_other_way_to_answer_an_item_copies_them_too(sent):
    from flow_sdk.blocks import StreamInbox
    from flow_sdk.fs_store.origin.cloud_origin import CloudOrigin
    from flow_sdk.ingest.session import MergedSession
    from flow_sdk.sources.values.items import EmailMessageData, MessageItem, UserProfile

    message, source, conversation = await _arrival("gmail", "amit@example.com", {"address": "me@example.com"})
    await conversation.add_people(["dana@example.com"])

    stream_inbox = StreamInbox("me@example.com", provider="gmail")
    stream_inbox._source = source
    assert (await stream_inbox.reply_spec(message.item, body="On it.")).cc == ["dana@example.com"]

    def at(key):
        return CloudOrigin(kind="gmail", namespace="me@example.com", key=key)

    amit = UserProfile(origin=at("amit@example.com"), address="amit@example.com")
    item = MessageItem(
        origin=at(message.item.external_id), data=EmailMessageData(text="hi", sender=amit, conversation=at(message.item.thread_key))
    )
    await MergedSession([SimpleNamespace(row=source, owns=lambda _item: True)]).reply(item, body="On it.")
    assert (sent[0]["to"], sent[0].get("cc")) == ("amit@example.com", "dana@example.com")


async def test_a_cc_to_a_channel_that_carries_none_is_refused_not_dropped():
    from flow_sdk.builtin.data_driver import DataDriver

    for provider in ("agentmail", "slack"):
        with pytest.raises(ValueError, match="sends no Cc"):
            await DataDriver.loaded(provider).send(None, thread_key="", to="amit@example.com", text="hi", cc="dana@example.com")
