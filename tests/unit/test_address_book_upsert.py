"""Address-book alignment: User.upsert_contact + the conversation scan.

Covers the generalized contact identity model (email OR user_id OR both) and the
single scan routine reused by the Refresh button (global) and the contact-detail
Conversations tab (scoped).
"""
from __future__ import annotations

import asyncio

import pytest

from flow_sdk.api.api_types.identifier import is_valid_entity_id


@pytest.mark.asyncio
async def test_concurrent_rosters_learn_one_new_contact():
    from flow_sdk.builtin.user import User

    email = "shared-participant@example.com"
    contacts = await asyncio.gather(*(User.upsert_contact(email=email) for _ in range(5)))
    assert len({c.id for c in contacts}) == 1
    assert len(await User.get_all({"email": email})) == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_upsert_by_email_creates_and_dedups_and_backfills():
    from flow_sdk.builtin.user import User

    a = await User.upsert_contact(email="alice@example.com")
    assert a is not None and a.email == "alice@example.com"
    assert is_valid_entity_id(a.id)  # local id is a minted v4/v5 UUID

    # Same email → same row, no duplicate; name backfilled.
    b = await User.upsert_contact(email="alice@example.com", name="Alice Example")
    assert b.id == a.id
    assert b.name == "Alice Example"

    everyone = await User.get_all({"email": "alice@example.com"})
    assert len(everyone) == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_upsert_by_user_id_email_less():
    from flow_sdk.builtin.user import User

    # A hub id that is NOT a UUID — must never become the local entity id.
    c = await User.upsert_contact(user_id="alice-hub-id", name="Alice")
    assert c is not None
    assert c.user_id == "alice-hub-id"
    assert c.email is None
    assert c.id != "alice-hub-id"
    assert is_valid_entity_id(c.id)

    # Re-upsert same user_id → same row (deterministic, no dup).
    again = await User.upsert_contact(user_id="alice-hub-id")
    assert again.id == c.id
    rows = await User.get_all({"user_id": "alice-hub-id"})
    assert len(rows) == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_upsert_matches_by_user_id_then_backfills_email():
    from flow_sdk.builtin.user import User

    c = await User.upsert_contact(user_id="bob-hub-id")
    # Later we learn Bob's email + name for the same hub id.
    merged = await User.upsert_contact(user_id="bob-hub-id", email="bob@x.io", name="Bob")
    assert merged.id == c.id
    assert merged.email == "bob@x.io"
    assert merged.name == "Bob"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_upsert_matches_participant_that_carries_local_id():
    from flow_sdk.builtin.user import User

    seed = await User.upsert_contact(email="carol@example.com")
    # A local-origin participant carries the local entity id as its user_id.
    same = await User.upsert_contact(user_id=seed.id, name="Carol Example")
    assert same.id == seed.id
    assert same.name == "Carol Example"


async def _mk_conv(conv_id: str, participants: list[dict]):
    from flow_sdk.builtin.conversation import Conversation

    conv = Conversation(id=conv_id, members=participants)
    await conv.save()
    return conv


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_scan_address_book_learns_all_rosters():
    from flow_sdk.app.actions.address_book_action import scan_address_book
    from flow_sdk.builtin.user import User

    await _mk_conv("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", [
        {"email": "alice@example.com", "name": "Alice Example"},
        {"user_id": "hub-bob", "name": "Bob Example"},  # email-less
    ])
    await _mk_conv("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", [
        {"user_id": "hub-carol", "email": "carol@example.com", "name": "Carol Example"},
    ])

    # The session DB is not reset between tests (see the scoped test below), so an
    # unscoped scan also sees conversations other tests created. Assert at least
    # this test's two were scanned, not that they're the only two; the rosters
    # learned below prove both of these conversations were actually processed.
    result = await scan_address_book()
    assert result["scanned_conversations"] >= 2

    assert await User.get_by_identity(email="alice@example.com") is not None
    assert await User.get_by_identity(user_id="hub-bob") is not None  # email-less learned
    assert await User.get_by_identity(email="carol@example.com") is not None

    # Idempotent: a second scan creates no duplicates.
    await scan_address_book()
    assert len(await User.get_all({"user_id": "hub-bob"})) == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_scoped_scan_returns_only_matching_conversations():
    from flow_sdk.app.actions.address_book_action import scan_address_book
    from flow_sdk.builtin.user import User

    # Unique identities: the session DB is not reset between tests, so scope by a
    # token no other test uses and assert on this test's two conversations.
    await _mk_conv("cccccccc-cccc-4ccc-8ccc-cccccccccccc", [
        {"email": "scoped-alice@example.com", "name": "Alice"},
    ])
    await _mk_conv("dddddddd-dddd-4ddd-8ddd-dddddddddddd", [
        {"user_id": "hub-carol-scoped", "email": "carol-scoped@example.com", "name": "Carol"},
    ])

    carol = await User.upsert_contact(user_id="hub-carol-scoped", email="carol-scoped@example.com")
    scoped = await scan_address_book(user_tokens=carol.identity_tokens())
    ids = {c["id"] for c in scoped["conversations"]}
    assert "dddddddd-dddd-4ddd-8ddd-dddddddddddd" in ids
    assert "cccccccc-cccc-4ccc-8ccc-cccccccccccc" not in ids


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_upsert_normalizes_email_case_and_dedups():
    """Mixed-case input (e.g. 'Frank@…') must store lowercase and dedup against
    the lowercase row — the casing mismatch that made a hub invitation
    invisible to its recipient."""
    from flow_sdk.builtin.user import User, normalize_email

    assert normalize_email("  Frank@Example.COM ") == "frank@example.com"
    assert normalize_email(None) is None
    assert normalize_email("   ") is None

    a = await User.upsert_contact(email="Mixed.Case@Example.COM", name="Mixy")
    assert a is not None and a.email == "mixed.case@example.com"

    # Any casing resolves to the same row — no duplicate contact.
    b = await User.upsert_contact(email="mixed.case@example.com")
    assert b.id == a.id
    c = await User.get_user_by_email("MIXED.CASE@EXAMPLE.COM")
    assert c is not None and c.id == a.id
    rows = await User.get_all({"email": "mixed.case@example.com"})
    assert len(rows) == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_invitation_recipient_email_normalized():
    from flow_sdk.builtin.invitation import Invitation

    inv = Invitation(recipient_email=" Frank@Example.COM ")
    assert inv.recipient_email == "frank@example.com"
    via_validate = Invitation.model_validate({"recipient_email": "UPPER@CASE.IO"})
    assert via_validate.recipient_email == "upper@case.io"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_person_learned_by_id_then_by_email_ends_as_one_row():
    from flow_sdk.builtin.user import User

    # A roster gives the hub id, a bundle sender gives the email: two rows.
    by_id = await User.upsert_contact(user_id="hub-dana", name="Dana")
    by_email = await User.upsert_contact(email="dana@example.com")
    assert by_id.id != by_email.id

    # A sighting with both proves they are one person: the rows are folded.
    merged = await User.upsert_contact(user_id="hub-dana", email="dana@example.com")
    assert merged.id == by_email.id
    assert merged.user_id == "hub-dana"
    assert merged.name == "Dana"  # carried over from the folded row
    assert [u.id for u in await User.get_all({"user_id": "hub-dana"})] == [merged.id]
    assert await User.get_one({"id": by_id.id}) is None


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_rows_already_sharing_a_hub_id_fold_on_the_next_sighting():
    from flow_sdk.builtin.user import User

    # Two rows left behind by the old writer: same hub id, one has the email.
    bare = User(user_id="hub-erez", name="Erez")
    await bare.save()
    full = User(user_id="hub-erez", email="erez@example.com", name="Erez")
    await full.save()

    # An id-only sighting (a roster scan) is enough to fold them.
    kept = await User.upsert_contact(user_id="hub-erez")
    rows = await User.get_all({"user_id": "hub-erez"})
    assert [u.id for u in rows] == [kept.id]
    assert kept.email == "erez@example.com"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_sender_still_in_two_rows_is_found_not_an_error():
    """An inbound message's trust check reads the sender before any sighting folds the rows: two rows
    holding the hub id must resolve to one contact, or the message is never persisted."""
    from flow_sdk.builtin.user import User
    from flow_sdk.schema.data_spec.message_sender_spec import MessageSender

    await User(user_id="hub-noa", name="Noa").save()
    await User(user_id="hub-noa", email="noa@example.com", name="Noa").save()

    found = await User.find_for_sender(MessageSender.user("hub-noa"))
    assert found is not None and found.user_id == "hub-noa"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_contact_known_only_by_a_channel_address_is_saved_and_found():
    from flow_sdk.builtin.user import User
    from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile
    from flow_sdk.schema.data_spec.message_sender_spec import MessageSender

    phone = ContactProfile(channel="whatsapp", address="+972 50 555 0142", name="Dana")
    dana = await User.upsert_contact(name="Dana", profile=phone)
    assert dana is not None and dana.email is None and dana.user_id is None
    assert (await User.upsert_contact(profile=phone)).id == dana.id, "the same profile is the same contact"
    assert (await User.find_by_profile("whatsapp", " +972 50 555 0142 ")).id == dana.id
    assert await User.find_by_profile("telegram", "+972 50 555 0142") is None, "an address belongs to its channel"

    assert not await User.sender_trusted(MessageSender.external("whatsapp", "+972 50 555 0142")), "nobody starts trusted"
    dana = await dana.add_profile("gmail", "Dana@Acme.example")
    assert len((await dana.add_profile("gmail", "dana@acme.example")).profiles) == 2, "adding a profile twice adds it once"
    await dana.set_trusted(True)
    assert await User.sender_trusted(MessageSender.external("gmail", "dana@acme.example"))
    assert await User.sender_trusted(MessageSender.external("whatsapp", "+972 50 555 0142"))


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_an_email_contact_is_the_sender_of_mail_from_that_address():
    from flow_sdk.builtin.user import User
    from flow_sdk.schema.data_spec.message_sender_spec import MessageSender

    noa = await User.upsert_contact(email="noa.trust@example.com", user_id="hub-noa-trust")
    assert (await User.find_for_sender(MessageSender.external("gmail", "Noa.Trust@example.com"))).id == noa.id
    assert (await User.find_for_sender(MessageSender.user("hub-noa-trust"))).id == noa.id
    assert await User.find_for_sender(MessageSender.agent("some-agent")) is None
