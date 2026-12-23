"""One line of the address book (``GET graph/contacts``, ``flow contacts``): a person or a room.

Both say what they are to the project asked about (``project``) and which projects hold them as a
stakeholder (``projects``). A person is one human whatever number of contact rows name them.
"""

from __future__ import annotations

from typing import Literal, Optional

from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile
from flow_sdk.schema.data_spec.contact_ref_spec import ContactRef
from flow_sdk.schema.data_spec.spec import DataSpec


class ProjectRef(DataSpec):
    id: str
    name: str


class _Line(DataSpec):
    name: Optional[str] = None
    project: Optional[Literal["member", "stakeholder"]] = None
    projects: tuple[ProjectRef, ...] = ()


class AddressBookPerson(_Line):
    kind: Literal["person"] = "person"
    id: str
    email: Optional[str] = None
    user_id: Optional[str] = None
    trusted: bool = False
    profiles: tuple[ContactProfile, ...] = ()

    @property
    def ref(self) -> ContactRef:
        return ContactRef(kind="person", name=self.name, user_id=self.user_id, email=self.email)


class AddressBookRoom(_Line):
    kind: Literal["room"] = "room"
    channel: str
    address: str
    #: The conversation held in it, if it has one.
    conversation_id: Optional[str] = None

    @property
    def ref(self) -> ContactRef:
        return ContactRef(kind="room", name=self.name, channel=self.channel, address=self.address)


__all__ = ["AddressBookPerson", "AddressBookRoom", "ProjectRef"]
