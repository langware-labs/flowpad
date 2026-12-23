"""Unit tests for the ContactsGroup entity (local address-book groups).

Contract under test (no LLM, no server):
  * A group persists ``name`` + participant-shaped ``contacts`` and both
    round-trip a save → reload.
  * The type is registered (entity class + type metadata) so the generic
    graph CRUD path can serve it.
"""

import pytest

from flow_sdk.builtin.contacts_group import ContactsGroup
from flow_sdk.schema.type_info import register_all
from flow_sdk.schema.types import EntityType

register_all()


MEMBERS = [
    {"user_id": "hub-1", "email": "alice@example.com", "name": "Alice"},
    {"email": "bob@example.com", "name": "Bob"},
]


@pytest.mark.asyncio
async def test_contacts_group_roundtrip():
    group = ContactsGroup(name="my-class", contacts=list(MEMBERS))
    await group.save()

    loaded = await ContactsGroup.get_by_id(group.id)
    assert loaded is not None
    assert loaded.name == "my-class"
    assert loaded.contacts == MEMBERS

    # Serialized form carries the members (what the frontend adopts).
    dump = loaded.model_dump(mode="json")
    assert dump["type"] == EntityType.CONTACTS_GROUP.value
    assert dump["contacts"] == MEMBERS


@pytest.mark.asyncio
async def test_contacts_group_registered():
    from flow_sdk.fs_store.schema_registry import SchemaRegistry

    # Entity class registered (models/entities.py import) and type metadata
    # registered (contacts_group_type_info picked up by register_all).
    assert SchemaRegistry.get_entity_cls("contacts_group") is ContactsGroup
    assert "contacts_group" in SchemaRegistry.get_all_types()
    assert SchemaRegistry.get_icon("contacts_group") == "Users"


def test_a_group_member_is_a_person_contact_ref_keyed_like_the_ts_sdk():
    from flow_sdk.builtin.contacts_group import ContactsGroup
    from flow_sdk.fs_store.schema_registry import SchemaRegistry
    from flow_sdk.schema.data_spec._kinds import register_builtin_kinds
    from flow_sdk.schema.data_spec.address_book_spec import AddressBookRoom
    from flow_sdk.schema.data_spec.contact_ref_spec import ContactRef

    register_builtin_kinds()
    assert SchemaRegistry.kind_type("contacts.ref") is ContactRef

    group = ContactsGroup(contacts=[
        {"email": "Noa@Example.com", "name": "Noa", "stray": 1},
        {"channel": "whatsapp", "address": "+15550001111", "name": "Wa"},
    ])
    noa, wa = group.member_refs
    assert (noa.kind, noa.key) == ("person", "noa@example.com")
    assert wa.key == "whatsapp:+15550001111"
    assert AddressBookRoom(channel="slack", address="C1", name="dev").ref.key == "room:slack:c1"
