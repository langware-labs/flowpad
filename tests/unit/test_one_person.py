"""One person, known everywhere: the person key, trust per account, the user's own accounts, where two people talk, and
the join of contacts that were one person."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.user import User
from flow_sdk.contacts import own
from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind, ContactProfile, person_key
from flow_sdk.schema.data_spec.message_sender_spec import MessageSender

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

CASES = json.loads((Path(__file__).parents[1] / "fixtures" / "person_keys.json").read_text())


def number() -> str:
    """A phone number no other test has: the database is shared."""
    return "999" + str(int(mint_uuid()[:8], 16)).zfill(10)


@pytest.fixture
async def me():
    user = await User.get_local() or await User(uname="local", email=f"me-{mint_uuid()}@example.com", name="Me").save()
    user.profiles, user.linked_at, user.trusted, user.user_id, user.name = [], {}, False, None, "Me"
    return await user.save()


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['channel']}:{c['address'].strip()}")
async def test_the_person_key(case):
    assert person_key(AddressKind(case["kind"]), case["channel"], case["address"]) == case["key"]


async def test_a_name_follows_the_person_and_trust_stays_on_the_account():
    phone = number()
    dana = await User.upsert_contact(name="Dana", profile=ContactProfile(channel="whatsapp", address=phone))
    await dana.set_trusted(True)
    calling = MessageSender.external("voice", f"+{phone[:3]} {phone[3:6]}-{phone[6:]}")

    assert (await User.find_for_sender(calling)).id == dana.id, "the number she writes from calls: it is Dana"
    assert not await User.sender_trusted(calling), "anybody can call from her number"
    await User.trust_senders([(calling, None)])
    assert await User.sender_trusted(calling), "trusting her there puts that account on her card"

    dana = await (await User.get_by_id(dana.id)).remove_profile("voice", phone)
    await dana.set_blocked(True)
    assert await User.sender_blocked(calling), "a block is on the person, wherever they write from"


async def test_the_users_own_accounts_are_trusted_where_the_channel_proves_who_writes(me):
    phone, typed = number(), number()
    await own._join([ContactProfile(channel="whatsapp", address=phone), ContactProfile(channel="voice", address=phone)])
    me = await (await User.get_local()).add_profile("whatsapp", typed)
    assert await User.sender_trusted(MessageSender.external("whatsapp", phone))
    assert await User.sender_trusted(MessageSender.user(me.id))
    assert not await User.sender_trusted(MessageSender.external("voice", phone)), "caller id is only what the caller says"
    assert not await User.sender_trusted(MessageSender.external("gmail", me.email)), "so is the From of a mail"
    typed_here = MessageSender.external("whatsapp", typed)
    assert (await User.find_for_sender(typed_here)).id == me.id and not await User.sender_trusted(typed_here)
    await own._join([ContactProfile(channel="whatsapp", address=f"+{typed}")])
    assert await User.sender_trusted(typed_here), "the user connected it now"


async def test_connecting_an_account_puts_it_on_the_users_own_profile_once(me, monkeypatch):
    phone, agents = number(), number()
    saved = await User.upsert_contact(name="Me, on my phone", profile=ContactProfile(channel="whatsapp", address=phone))

    from flow_sdk.builtin.data_driver import DataDriver

    key = DataDriver.loaded("flow_whatsapp").cls.identity_config_key

    def linked(address, owner=None):
        return SimpleNamespace(id=mint_uuid(), provider="flow_whatsapp", channel="whatsapp", owner=owner, account_key="",
                               account_identities=[], config={key: address})

    source = linked(phone)
    await own.learn_account(linked(agents, owner=f"agent-{mint_uuid()}"))
    await own.learn_account(source)
    me = await User.get_local()
    assert [(p.channel, p.address) for p in me.profiles] == [("whatsapp", phone)], "an agent's account is nobody's"
    assert await User.get_by_id(saved.id) is None, "the contact that was the user all along is their own row now"

    me = await me.remove_profile("whatsapp", phone)
    await own._join(await own._connected(me, source))
    assert not (await User.get_local()).profiles, "what the user took off stays off at the next start"
    await own.learn_account(source)
    assert (await User.get_local()).profiles, "connecting it again brings it back"

    monkeypatch.setattr("flow_sdk.builtin.trigger_arming._deployed_agent_machine", lambda: True)
    await own.learn_account(linked(number()))
    assert len((await User.get_local()).profiles) == 1, "a machine that serves an agent has no person"


async def test_somebody_else_signing_in_starts_a_new_profile(me):
    first, second = str(mint_uuid()), str(mint_uuid())
    mail = f"work-{mint_uuid()}@example.com"
    me = await own._signed_in_as({"id": first, "email": mail, "name": "Work Me"})
    assert me.user_id == first and me.lists("email", mail), "the hub's email is one more account of theirs"
    assert me.name == "Work Me", "called what their account is called, here and in the app"
    me.name, me.name_overridden = "Typed by me", True
    await me.save()
    assert (await own._signed_in_as({"id": first, "email": mail, "name": "Work Me"})).name == "Typed by me"
    me = await own._signed_in_as({"id": second, "email": f"b-{mail}", "name": "Second"})
    assert me.name == "Second", "the name the last one typed is not theirs"
    assert (me.user_id, me.email, me.profiles) == (second, f"b-{mail}", [])
    stale = await User(user_id=str(mint_uuid()), email=mail).save()
    me = await own._signed_in_as({"id": first, "email": mail})
    assert me.email == mail and await User.get_by_id(stale.id) is None, "the hub gives an email to one account"


async def test_a_person_learned_twice_at_once_is_one_row(me):
    hub_id, dana = mint_uuid(), mint_uuid()
    await asyncio.gather(  # what a sign-in does: the conversation list names the user while their profile learns the account
        User.upsert_contact(user_id=hub_id, name="Me"), own._signed_in_as({"id": hub_id, "email": None}),
        User.upsert_contact(user_id=dana, name="Dana"), User.upsert_contact(user_id=dana, name="Dana"),
    )
    assert [row.id for row in await User.holding([f"flowpad:{hub_id}"])] == [me.id]
    assert len(await User.holding([f"flowpad:{dana}"])) == 1


async def test_somebody_a_channel_knows_by_name_is_found_in_any_alphabet():
    from flow_sdk.contacts.identity import key_of, like_patterns

    name = f"דנה לוי {mint_uuid()[:6]}"
    dana = await User.upsert_contact(name=name, profile=ContactProfile(channel="linkedin", address=name))
    assert (await User.find_by_address("linkedin", name)).id == dana.id
    assert "%" not in like_patterns([key_of("linkedin", name)])[0], "the search is not the whole table"


async def test_where_two_people_talk_is_every_channel_newest_first():
    phone, mail, hub = number(), f"dana-{mint_uuid()}@example.com", str(mint_uuid())
    dana = await User.upsert_contact(name="Dana", email=mail, user_id=hub,
                                     profile=ContactProfile(channel="whatsapp", address=phone))
    made = [
        Conversation(channel="voice", participants=[ContactProfile(channel="voice", address=f"+{phone}")]),
        Conversation(channel="gmail", address=[mail.upper()]),
        Conversation(members=[{"user_id": hub, "name": "דנה"}]),
        Conversation(channel="slack", participants=[ContactProfile(channel="slack", address="USOMEBODY")]),
    ]
    for conversation in made:
        await conversation.save()
    talks = await dana.conversations()
    assert {c.id for c in talks} == {c.id for c in made[:3]}
    assert [c.updated_date for c in talks] == sorted((c.updated_date for c in talks), reverse=True)
    assert len(await dana.conversations(limit=2)) == 2


async def test_contacts_that_are_one_person_are_joined_once(me):
    from flow_sdk.migrations.migration_2026_12_join_contacts import lift

    hub, phone, other = str(mint_uuid()), number(), number()
    mail = f"join-{mint_uuid()}@example.com"
    book = await User(name="Dana", email=mail, user_id=hub, trusted=True).save()
    desk = await User(profiles=[ContactProfile(channel="helpdesk", address=hub, name="Dana L")]).save()
    refused = await User(user_id=hub, blocked=True, profiles=[ContactProfile(channel="slack", address=phone)]).save()
    mine = await User(profiles=[ContactProfile(channel="helpdesk", address=me.id)]).save()
    trusted = await User(trusted=True, profiles=[ContactProfile(channel="whatsapp", address=other)]).save()
    caller = await User(profiles=[ContactProfile(channel="voice", address=f"+{other}")]).save()

    third = number()
    one, two = [await User(user_id=str(mint_uuid()), email=f"{n}-{mint_uuid()}@example.com").save() for n in ("one", "two")]
    between = await User(user_id=None, profiles=[ContactProfile(channel="gmail", address=one.email),
                                                 ContactProfile(channel="gmail", address=two.email),
                                                 ContactProfile(channel="whatsapp", address=third)]).save()

    planned = await lift()
    assert await User.get_by_id(desk.id) is not None, "a dry run changes nothing"
    done = await lift(dry_run=False)
    assert set(planned.moved) == set(done.moved) >= {str(r.id)[:8] for r in (desk, refused, mine, between)}

    dana = await User.get_by_id(book.id)
    assert dana.lists("helpdesk", hub) and dana.lists("slack", phone)
    assert dana.blocked and not dana.trusted, "a block wins over trust"
    assert (await User.get_local()).lists("helpdesk", me.id)
    assert await User.get_by_id(trusted.id) and await User.get_by_id(caller.id), "one number, judged differently"
    assert await User.get_by_id(one.id) and await User.get_by_id(two.id), "two accounts, joined by nothing in between"
    assert str(caller.id)[:8] in done.apart or str(trusted.id)[:8] in done.apart
    assert not (await lift(dry_run=False)).moved
