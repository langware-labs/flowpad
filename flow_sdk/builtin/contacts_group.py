"""ContactsGroup — a named, local address-book group of people.

It holds each member's account (a ``ContactProfile``: a Flowpad user is ``flowpad`` + their hub id, somebody known by
email is ``email`` + the address), so a member is the same person here as everywhere else (``contacts.identity``) and
needs no contact row to belong. Purely local (never synced to the hub).

CRUD is entirely generic: ``POST/GET /graph/contacts_group`` via the catch-all graph router; no bespoke actions.
"""

from __future__ import annotations

from flow_sdk.api.api_types.api_field import APIField
from flow_sdk.core import Entity
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile
from flow_sdk.schema.types import EntityType


class ContactsGroup(Entity):
    type: str = APIField(default=EntityType.CONTACTS_GROUP.value)
    name: str = APIField("", description="Display name of the contacts group")
    contacts: list[ContactProfile] = APIField(default_factory=list, description="The members, an account each")
    computed: bool = APIField(
        default=False,
        description="Frontend-computed group (auto-derived membership); never persisted",
    )
