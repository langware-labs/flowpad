"""C5 — stream-inbox-search finds bodies in both residences.

Under the reference model a channel message's body lives on its SourceItem
(the FlowMessage row is a blank reference) while a hub-native message's lives
on the row. The action must find both, and a reference row's stored ``text``
(always ``""``) must never false-match.
"""
from __future__ import annotations

import json
import uuid

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.source_item import SourceItem

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


async def _search(client, needle: str = "", **boxes) -> list[str]:
    response = await client.post("/api/v1/graph/stream-inbox-search", json={"q": needle, **boxes})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "SUCCESS", body
    return body["data"]["conversation_ids"]


@pytest.mark.asyncio
async def test_search_hits_channel_bodies_and_native_text(bootstrapped_client):
    marker = uuid.uuid4().hex[:12]
    conv_channel, conv_native = str(uuid.uuid4()), str(uuid.uuid4())

    item = SourceItem(
        id=str(uuid.uuid4()),
        data_source_id=str(uuid.uuid4()),
        provider="agent",
        kind="content.message.chat",
        external_id="1725000000.000100",
        name="standup",
        body=f"deploy is blocked on {marker}-slack",
        author_external_id="U1",
    )
    await item.save(notify=False)
    ref = FlowMessage(
        id=str(uuid.uuid4()),
        conversation_id=conv_channel,
        text="",
        source_item_id=item.id,
    )
    await ref.save(notify=False)

    native = FlowMessage(
        id=str(uuid.uuid4()),
        conversation_id=conv_native,
        text=f"hub thread mentioning {marker}-native",
    )
    await native.save(notify=False)

    assert await _search(bootstrapped_client, f"{marker}-slack") == [conv_channel]
    assert await _search(bootstrapped_client, f"{marker}-native") == [conv_native]
    both = await _search(bootstrapped_client, marker)
    assert set(both) == {conv_channel, conv_native}
    assert await _search(bootstrapped_client, f"{marker}-nothing") == []


@pytest.mark.asyncio
async def test_from_and_subject_search_every_conversation_and_narrow_each_other(bootstrapped_client):
    marker = uuid.uuid4().hex[:12]
    by_name, by_address, member_only = (str(uuid.uuid4()) for _ in range(3))
    await Conversation(id=by_name, title=f"Invoice {marker}").save(notify=False)
    await Conversation(id=by_address, title=f"Roadmap {marker}").save(notify=False)
    # In the conversation without having written in it.
    await Conversation(id=member_only, title="Kickoff", members=[{"name": f"Dana {marker}"}]).save(notify=False)
    await FlowMessage(
        id=str(uuid.uuid4()), conversation_id=by_name, text="", sender_name=f"Dana {marker}", sender_id="email:d@x.io"
    ).save(notify=False)
    await FlowMessage(
        id=str(uuid.uuid4()), conversation_id=by_address, text="", sender_name="Sam", sender_id=f"email:sam@{marker}.io"
    ).save(notify=False)

    assert set(await _search(bootstrapped_client, **{"from": f"dana {marker}"})) == {by_name, member_only}
    assert await _search(bootstrapped_client, **{"from": f"@{marker}.io"}) == [by_address]
    assert set(await _search(bootstrapped_client, subject=marker)) == {by_name, by_address}
    assert await _search(bootstrapped_client, subject=marker, **{"from": f"dana {marker}"}) == [by_name]


@pytest.mark.asyncio
async def test_an_automations_row_is_found_by_what_it_says(bootstrapped_client):
    marker = uuid.uuid4().hex[:12]

    async def wrote(title: str, *statuses: str, private: bool = False) -> str:
        conv_id = str(uuid.uuid4())
        said = [FlowMessage(id=str(uuid.uuid4()), conversation_id=conv_id, text="hi", is_draft=private, automation={
            "trigger_id": str(uuid.uuid4()), "name": f"{marker} helper", "action": "run_script", "status": status,
        }) for status in statuses]
        pointers = [{"typeid": str(m.typeid), "ts": f"2026-12-0{i + 1}T09:00:00+00:00"} for i, m in enumerate(said)]
        conv = Conversation(id=conv_id, title=title, channel=None if private else "automations",
                            message_ids=json.dumps([] if private else pointers))
        for row in (*said, conv):
            await row.save(notify=False)
        return conv_id

    failing, recovered = await wrote("Backup", "done", "failed"), await wrote("Sync", "failed", "done")
    answered = await wrote("Invoice 2291", "done", private=True)

    async def found(subject: str, *kinds: str, **boxes: str) -> set[str]:
        hits = await _search(bootstrapped_client, subject=subject, automation=list(kinds), **boxes)
        return {failing, recovered, answered} & set(hits)

    assert await found("fail", "failed") == {failing}, "how the newest one ended, not one before it"
    assert await found("script", "run_script") == {failing, recovered, answered}
    assert await found(f"{marker} help") == {failing, recovered, answered}, "its name, on a person's row too"
    assert await found("script", "run_script", **{"from": "flowpad"}) == {failing, recovered}


@pytest.mark.asyncio
async def test_blank_query_matches_nothing_rather_than_everything(bootstrapped_client):
    assert await _search(bootstrapped_client, "   ") == []


@pytest.mark.asyncio
async def test_tag_filter_keeps_a_conversation_with_any_ticked_tag_or_a_tag_under_one(bootstrapped_client):
    root = f"t{uuid.uuid4().hex[:8]}"
    conversations = {}
    for tag in ("support.billing", "sales", "urgent"):
        conversations[tag] = str(uuid.uuid4())
        await FlowMessage(id=str(uuid.uuid4()), conversation_id=conversations[tag], text="hi", tags=[f"{root}.{tag}"]).save(notify=False)

    async def tagged(*tags: str) -> set[str]:
        response = await bootstrapped_client.post(
            "/api/v1/graph/stream-inbox-search", json={"q": "", "tags": [f"{root}.{tag}" for tag in tags]}
        )
        assert response.status_code == 200, response.text
        return set(response.json()["data"]["conversation_ids"])

    assert await tagged("sales", "urgent") == {conversations["sales"], conversations["urgent"]}
    assert await tagged("support") == {conversations["support.billing"]}
