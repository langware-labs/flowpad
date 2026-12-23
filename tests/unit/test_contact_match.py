"""Trusting a sender who is no Flowpad user asks the matcher who they are; the row shows the question,
and Match moves the profile onto that Flowpad user. Only the agent is doubled (``ComputeOp.call``)."""
import asyncio
import json
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
from flow_sdk.builtin.compute_op import ComputeOp
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.user import User
from flow_sdk.contacts import match
from flow_sdk.core.compute_op.durable import _tasks
from flow_sdk.schema.data_spec.contact_match_spec import ContactMatchSpec
from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue
from flow_sdk.stream_inbox import message_tags, trust
from tests.pytest_plugin import async_context

FOLDER = Path(match.__file__).parents[1] / "system_projects/flowpad_assistant/agentic-assets/compute_op/contact-match"
BLOCK = ComputeOp(id=json.loads((FOLDER / "compute_op.json").read_text())["id"], name="contact-match", asset_ref=str(FOLDER))


@pytest.fixture
def agent(monkeypatch):
    """Answers ``seen.answer`` (else the first Flowpad user in the digest); ``seen`` is the digests it got."""

    class Seen(list):
        answer: str | None = None

    seen = Seen()

    async def call(op, *, input, **_kw):
        seen.append(input)
        return ReturnedValue.satisfied(value=ContactMatchSpec(candidate=seen.answer or input.people[0].id, reasons=["Same name"]))

    async def block():
        return BLOCK

    monkeypatch.setattr(match, "_block", block)
    monkeypatch.setattr(ComputeOp, "call", lambda op, **kw: call(op, **kw))
    monkeypatch.setattr(message_tags, "wake", lambda _id: None)
    return seen


async def github_message(conversation_id: str, handle: str):
    return await materialize_flow_message(
        {"id": str(mint_uuid()), "text": "Please review hub PR #1349", "sender_name": handle,
         "sender": {"kind": "external", "channel": "github_pr", "address": handle}}, conversation_id,
        someone_typeid=None, remote=True, notify=False, emit_live_create=True, classify_message=True)


async def row(conversation_id: str):
    return (await Conversation.get_by_id(conversation_id)).sender_contact


@async_context
async def test_trust_asks_who_the_sender_is_and_match_moves_them_onto_that_flowpad_user(agent):
    gadi = await User.upsert_contact(user_id=str(mint_uuid()), email=f"gadi-{mint_uuid()}@langware.ai", name="Gadi Tunes")
    agent.answer = str(gadi.id)  # a shared database holds other users, so the digest's first is anyone
    conversation_id, handle = str(mint_uuid()), f"GadiTunes{mint_uuid()[:6]}"
    held = await github_message(conversation_id, handle)
    assert held.message_processing.classification == "blocked"

    await User.trust_senders(await trust.held_senders(conversation_id))
    await asyncio.gather(*tuple(_tasks))

    assert agent and agent[0].address == handle and str(gadi.id) in {p.id for p in agent[0].people}
    shown = await row(conversation_id)
    assert shown.display_name == handle and not shown.matching
    assert shown.candidates[0].id == str(gadi.id) and shown.candidates[0].reasons == ["Same name"], "the row's ?"

    source = await User.get_by_id(shown.id)
    await match.accept(source, await User.get_by_id(gadi.id))

    linked = await row(conversation_id)
    assert linked.id == str(gadi.id) and linked.display_name == "Gadi Tunes" and linked.candidates == []
    gadi = await User.get_by_id(gadi.id)
    assert gadi.has_profile("github_pr", handle) and gadi.trusted and f"github_pr:{handle}" in gadi.linked_at
    assert await User.get_by_id(source.id) is None, "one person, one row"


@async_context
async def test_not_him_closes_the_question_for_good(agent):
    await User.upsert_contact(user_id=str(mint_uuid()), email=f"gadi-{mint_uuid()}@langware.ai", name="Gadi Tunes")
    conversation_id, handle = str(mint_uuid()), f"Stranger{mint_uuid()[:6]}"
    await github_message(conversation_id, handle)
    await User.trust_senders(await trust.held_senders(conversation_id))
    await asyncio.gather(*tuple(_tasks))
    contact = await User.get_by_id((await row(conversation_id)).id)
    asked = contact.match_candidate
    assert asked

    await match.refuse(contact)

    assert (await row(conversation_id)).candidates == []
    contact = await User.get_by_id(contact.id)
    assert contact.match_refused == [asked] and contact.match_candidate is None
    assert asked not in {str(p.id) for p in await match._people(contact)}, "never suggested again"
