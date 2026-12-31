import hashlib
import logging
import random
import string
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, ClassVar, Optional

from flow_sdk._compat import UTC

if TYPE_CHECKING:
    from flow_sdk.builtin.api_key import ApiKey

from fastapi import HTTPException
from pydantic import computed_field, field_validator

from flow_sdk.api.api_types.api_field import APIField, EntityField, Sharing
from flow_sdk.builtin.visitor import Visitor
from flow_sdk.contacts.identity import (
    email_key,
    is_phone,
    key_of,
    keys_of,
    like_patterns,
    sender_key,
    user_key,
)
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile
from flow_sdk.schema.data_spec.message_sender_spec import SenderKind

char_set = string.ascii_lowercase + string.digits


def normalize_email(email: str | None) -> str | None:
    """Canonical form for any email we adopt, store, compare, or send.

    Emails are case-insensitive in practice; a mixed-case copy that leaks into
    storage or a hub payload breaks exact-match lookups downstream (e.g. an
    invitation addressed to ``Tzahi@…`` never shows up for ``tzahi@…``). Every
    email entering the system goes through here: strip + lowercase, empty → None.
    """
    normalized = (email or "").strip().lower()
    return normalized or None


NAME_FROM_EMAIL_MAX = 20


def person_name(name: str | None, email: str | None = None, user_id: str | None = None) -> str:
    """The one name for a person — never empty, never "unknown", never an email: a real
    name, else ``john.doe@x`` -> ``John Doe`` (capped), else ``User <id[:6]>``. Same
    rule as the hub's ``name_from_email`` and the UI's ``personName``."""
    if name and name.strip() and "@" not in name:
        return name.strip()
    local = (email or name or "").strip().split("@")[0]
    words = [w for w in local.replace("_", ".").replace("+", ".").replace("-", ".").split(".") if w]
    derived = " ".join(w.capitalize() for w in words)[:NAME_FROM_EMAIL_MAX].strip()
    if derived:
        return derived
    return f"User {(user_id or '').strip()[:6]}" if (user_id or "").strip() else "Guest"


def _roster_value(member: dict, *keys: str) -> str | None:
    for key in keys:
        value = member.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def normalize_roster(members: list | None) -> list[dict]:
    """A roster in the local shape: ``email``/``name``/``picture`` filled from the hub's
    ``user_email``/``user_name``/``user_picture`` when missing; the email lowercased."""
    normalized: list[dict] = []
    for member in members or []:
        if not isinstance(member, dict):
            continue
        item = dict(member)
        email = normalize_email(_roster_value(member, "email", "user_email"))
        name = _roster_value(member, "name", "user_name")
        picture = _roster_value(member, "picture", "user_picture")
        if isinstance(item.get("email"), str):
            item["email"] = normalize_email(item["email"]) or ""
        if email and not item.get("email"):
            item["email"] = email
        if name and not item.get("name"):
            item["name"] = name
        if picture and not item.get("picture"):
            item["picture"] = picture
        normalized.append(item)
    return normalized


def recipient_user_id(value: object) -> str | None:
    """A hub user id fit to address an invitation with, or ``None``.

    Accepts a bare id, a ``"user-<uuid>"`` typeid string, or a ``TypeId``.
    Parsed by hand rather than through ``TypeId`` because a naked UUID would
    otherwise parse as a type name, not an id. Must be a real UUID or it's
    dropped, not passed through.
    """
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    if isinstance(value, TypeId):
        value = str(value)
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    user_prefix = f"{EntityType.USER.value}-"
    if candidate.startswith(user_prefix):
        candidate = candidate[len(user_prefix) :]
    # Anything left that is not a bare UUID (a "project-<id>" typeid, a name) is
    # not something this path may address.
    return candidate if is_valid_uuid(candidate) else None


def hash_password(salt: str, password: str) -> str:
    """Hash a password with the given salt using SHA256."""
    return hashlib.sha256(f"{salt}{password}".encode()).hexdigest()


class UserAlreadyExistsException(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(self.message)


class User(Entity):
    type: str = APIField(default=BuiltinEntityType.USER.value)
    name: str | None = APIField(None)
    picture: str | None = APIField(None)
    email: str | None = APIField(None)
    # Foreign hub/cloud identity of a contact, distinct from the local entity
    # ``id``. A hub ``user_id`` is often NOT a UUID v4/v5 (e.g. "alice-id"), so
    # per the entity-id policy it can never be adopted as ``User.id`` — the local
    # id stays a minted UUID, the hub id lives here. Lets a contact exist with a
    # user_id but no email (a participant we've only ever seen by hub id). The
    # local person's is the account they signed in with (``contacts.own``).
    user_id: str | None = APIField(None)
    last_login: datetime | None = APIField(None)
    onboarded: bool = APIField(default=False)
    #: What the person does ("Founder / Executive", or their own words), set by the welcome journey.
    occupation: str | None = APIField(None)
    #: This machine's own person (the one desktop user), as opposed to a contact.
    desktop: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    #: ``name`` was typed by the person, so bootstrap must not replace it from ``git config user.name``.
    name_overridden: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    # Optional cloud organization the user belongs to (one org, hub-authoritative).
    # Set on cloud login from the hub login payload; the org itself is materialized
    # locally as a remote=True Organization at this id. Role lives on the edge here,
    # not on the shared Organization entity. Defaults to "member".
    organization_id: str | None = APIField(None)
    organization_roles: list[str] = APIField(default_factory=lambda: ["reader"])
    # Credentials never leave this machine. They were bare pydantic defaults —
    # no policy at all — which resolved to SHARED, i.e. they would have ridden a
    # User share to the hub.
    #: This person's account on each channel. A contact's are added by the user; the local person's own are the
    #: accounts they connected (``contacts.own``). PRIVATE: people's addresses, a fact of this machine.
    profiles: list[ContactProfile] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    #: The user trusts this contact on every account they hold: what they write there may be classified and may
    #: start automations (``trusts``). PRIVATE and set only by the user (``set_trusted``); nobody starts trusted.
    trusted: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    #: The user blocked this contact: never trusted, and a conversation only blocked contacts wrote in is
    #: not listed. PRIVATE and set only by the user (``set_blocked``).
    blocked: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    #: The Flowpad user this contact may be (``contacts.match``), until the user answers: Match or Not them.
    match_candidate: str | None = APIField(None, sharing=Sharing.PRIVATE)
    match_reasons: list[str] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    #: The matcher's call at work for this contact.
    match_call: str | None = APIField(None, sharing=Sharing.PRIVATE)
    #: Contacts the user said this one is not ("Not them"): never suggested again.
    match_refused: list[str] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    #: When each account was linked onto this person, by ``channel:address``: by a match (the card's "New"), or on
    #: the local person's own by connecting it. That one stays when the user removes the account, so a restart
    #: does not add it back.
    linked_at: dict[str, datetime] = APIField(default_factory=dict, sharing=Sharing.PRIVATE)
    salt_: str | None = EntityField(default=None, sharing=Sharing.PRIVATE)
    hashed_password_: str | None = EntityField(default=None, sharing=Sharing.PRIVATE)
    _unique: ClassVar[list[str]] = ["email"]

    @field_validator("email", mode="before")
    @classmethod
    def _normalize_email(cls, v):
        # The canonical chokepoint: email is the ``_unique`` identity key, so
        # storing it lowercase-by-construction makes every write path (signup,
        # upsert, hub materialization, cloud-login mirror) dedup case-variants
        # for free. Hashing is salt-based (email not in the hash), so this is
        # safe. Non-str passes through untouched for pydantic to type-error.
        if v is None or isinstance(v, str):
            return normalize_email(v)
        return v

    def __init__(self, **data):
        super().__init__(**data)
        if not self.salt_:
            self.salt_ = str("".join(random.sample(char_set * 6, 10)))

    def hash_password(self, password: str):
        if not self.salt_:
            raise ValueError("Salt not set")
        self.hashed_password_ = hash_password(salt=self.salt_, password=password)

    def api_user(self) -> "User":
        """Return a sanitized copy of the user without sensitive fields"""
        self.salt_ = None
        self.hashed_password_ = None
        return self

    def to_participant(self, override_name: str | None = None) -> dict:
        name = override_name.strip() if override_name and override_name.strip() else (self.name or self.email or "")
        return {
            "user_id": self.id or "",
            "name": name,
            "email": normalize_email(self.email) or "",
        }

    @classmethod
    async def current_sender_participant(cls, override_name: str | None = None) -> dict:
        override = override_name.strip() if override_name and override_name.strip() else ""
        try:
            from flow_sdk.cli.app_config import get_principal
            from flow_sdk.cli.auth.credentials import credential_id
            from flow_sdk.cli.auth.hub_login import is_logged_in

            if is_logged_in():
                # The signed-in principal: a person, or the agent's Identity on its box.
                cloud_user = get_principal()
                if isinstance(cloud_user, dict) and cloud_user.get("id"):
                    email = normalize_email(str(cloud_user.get("email") or "")) or ""
                    return {
                        "user_id": credential_id(cloud_user),
                        "name": override or str(cloud_user.get("name") or email),
                        "email": email,
                    }
        except Exception:
            pass

        local_user = await cls.get_local()
        if local_user:
            return local_user.to_participant(override)
        return {"user_id": "", "name": override, "email": ""}

    @classmethod
    async def self_ids(cls) -> set[str]:
        """Every id the local user may be stamped with as a ``sender_id``.

        Send paths stamp either the cloud user id
        (``current_sender_participant`` when cloud-logged-in) or the local
        desktop user id (``local_sender_identity``, logged-out sends) — so any
        "is this message self-sent" check must accept both.
        """
        ids: set[str] = set()
        local_user = await cls.get_local()
        if local_user and local_user.id:
            ids.add(local_user.id)
        try:
            from flow_sdk.cli.app_config import get_principal
            from flow_sdk.cli.auth.credentials import credential_id
            from flow_sdk.cli.auth.hub_login import is_logged_in

            if is_logged_in():
                # The signed-in principal: a person, or the agent's Identity on its box.
                cloud_user = get_principal()
                if isinstance(cloud_user, dict) and cloud_user.get("id"):
                    ids.add(credential_id(cloud_user))
        except Exception:
            pass
        return ids

    @classmethod
    async def get_user_by_email(cls, email: str) -> "User | None":
        return await cls.get_one({"email": normalize_email(email)})

    @classmethod
    async def get_local(cls) -> "User | None":
        """Return the singleton desktop user (uname='local'), or None.

        Bootstrap (``server/routes/bootstrap.py``) creates this row at startup
        and refreshes its ``name`` field from ``git config user.name`` on
        every server boot (unless the user manually overrode it via
        update-local-user-name).
        """
        return await cls.get_one({"uname": "local"})

    @classmethod
    async def local_sender_identity(
        cls, override_name: str | None = None
    ) -> tuple[str | None, str]:
        """Return ``(sender_id, sender_name)`` for outbound messages.

        Single source of truth for the resolution chain used by share-task,
        ask-for-assistance, start-conversation, add-message, and
        headless replies:

        * ``sender_id`` ← local desktop user's id (None if no local user)
        * ``sender_name`` ← ``override_name.strip()`` if non-empty, else
          ``local_user.name`` (synced from ``git config user.name``), else
          ``local_user.email``, else ``""``.
        """
        local_user = await cls.get_local()
        if local_user:
            participant = local_user.to_participant(override_name)
            return participant.get("user_id") or None, participant.get("name") or ""
        return None, ""

    @property
    def is_local(self) -> bool:
        """This machine's own person, not a contact."""
        return self.uname == "local"

    @computed_field(json_schema_extra={"sharing": str(Sharing.PRIVATE)})
    @property
    def person_keys(self) -> list[str]:
        """Every key this person is known by (``contacts.identity``): their email, their Flowpad account, their
        accounts on channels. Somebody with one of them IS this person, on whatever channel."""
        return sorted({email_key(self.email), user_key(self.user_id), user_key(self.id), *keys_of(self.profiles)} - {""})

    @classmethod
    async def holding(cls, keys) -> list["User"]:
        """Every row that is one of the people ``keys`` name, the row to use first: the local person's, then the one
        with the email, then the one with the hub id. One person may sit in several until something shows it
        (``upsert_contact`` folds them)."""
        from flow_sdk.db.drivers.query import QueryFilter, any_like  # noqa: PLC0415

        keys = {k for k in keys if k}
        if not keys:
            return []
        net = [("profiles", pattern) for pattern in like_patterns(keys)]
        for kind, _, value in (key.partition(":") for key in sorted(keys)):
            net += [(field, value) for field in {"email": ("email",), "flowpad": ("user_id", "id")}.get(kind, ())]
        rows = await cls.get_all(QueryFilter(match=any_like(*net))) or []

        def rank(row: "User") -> tuple:
            return (not row.is_local, email_key(row.email) not in keys, user_key(row.user_id) not in keys)

        return sorted((row for row in rows if keys.intersection(row.person_keys)), key=rank)

    @classmethod
    async def get_by_identity(cls, user_id: str | None = None, email: str | None = None) -> "User | None":
        """The person with this Flowpad account (``user_id``: a hub id, or the id of a row here) or email."""
        rows = await cls.holding([email_key(email), user_key(user_id)])
        return rows[0] if rows else None

    @classmethod
    async def find_by_address(cls, channel: str, address: str) -> "User | None":
        """The person ``address`` on ``channel`` is: the one who holds that very account, else the one it belongs to
        by its key (a contact's WhatsApp number, seen on a call)."""
        rows = await cls.holding([key_of(channel, address)])
        return min(rows, key=lambda row: (not row.is_local, not row.holds(channel, address)), default=None)

    def holds(self, channel: str, address: str) -> bool:
        """Whether this very account is theirs, not only their person's: one of their profiles, their email, their
        Flowpad account. A phone number names one person everywhere, but is another account on each channel."""
        key = key_of(channel, address)
        return bool(self.lists(channel, address)) if is_phone(key) else key in self.person_keys

    def is_sender(self, sender) -> bool:
        """Whether this person is who ``sender`` names."""
        return sender_key(sender) in self.person_keys

    def trusts(self, sender) -> bool:
        """Whether what ``sender`` wrote may run: they are this person, on an account they hold (``holds``), and the
        user trusts them. The user's own accounts need no trusting: the Flowpad account, and each one they connected
        (``linked_at``) where the channel proves who writes (``MessageChannel.proves_sender``). A mail or a call that
        claims to be them does, and so does an account only typed on their card."""
        from flow_sdk.builtin.conversation_channel import class_speaking  # noqa: PLC0415

        if not self.is_sender(sender):
            return False
        if sender.kind is SenderKind.EXTERNAL and not self.holds(sender.channel, sender.address):
            return False
        if self.trusted or not self.is_local:
            return self.trusted
        if sender_key(sender) in (user_key(self.id), user_key(self.user_id)):
            return True
        channel = class_speaking(sender.channel)
        connected = any(f"{p.channel}:{p.address}" in self.linked_at for p in self.lists(sender.channel, sender.address))
        return connected and channel is not None and channel.proves_sender

    @classmethod
    async def contact_for_sender(cls, sender, name: str | None = None) -> "User | None":
        """The contact who wrote a message, added to the address book when new; None when it names nobody."""
        contact = await cls.find_for_sender(sender)
        if contact is not None or sender is None:
            return contact
        if sender.kind is SenderKind.EXTERNAL and sender.address:
            return await cls.upsert_contact(name=name, profile=ContactProfile(
                channel=sender.channel, address=sender.address, name=name or None))
        if sender.kind is SenderKind.USER and sender.id:
            return await cls.upsert_contact(user_id=sender.id, name=name)
        return None

    @classmethod
    async def find_for_sender(cls, sender) -> "User | None":
        """The person who wrote a message, from its typed ``MessageSender``; None for an agent or a stranger."""
        if sender is None or sender.kind is SenderKind.AGENT:
            return None
        if sender.kind is SenderKind.USER:
            return await cls.get_by_identity(user_id=sender.id)
        return await cls.find_by_address(sender.channel, sender.address)

    @classmethod
    async def sender_trusted(cls, sender) -> bool:
        """THE trust verdict on a message's sender (``trusts``). Every consumer asks here."""
        contact = await cls.find_for_sender(sender)
        return contact is not None and contact.trusts(sender)

    @classmethod
    async def sender_blocked(cls, sender) -> bool:
        """Whether a message's sender is a contact the user blocked: the person, on every channel."""
        rows = await cls.holding([sender_key(sender)])
        return any(row.blocked for row in rows) and not rows[0].is_local

    async def add_profile(self, channel: str, address: str, name: str | None = None) -> "User":
        """The user adds an account of this person. Idempotent on the account. What was held from it runs when they
        are trusted, and what they wrote there gets their name."""
        channel, address = (channel or "").strip(), (address or "").strip()
        if not channel or not address:
            raise ValueError("A profile needs a channel and an address.")
        account = ContactProfile(channel=channel, address=address, name=(name or "").strip() or None)
        if not self.list_account(account):
            return self
        saved = await self.save()
        await saved.accounts_added([account])
        return saved

    async def remove_profile(self, channel: str, address: str) -> "User":
        """The user takes an account off this person: nothing written from it is theirs any more."""
        removed = self.lists(channel, address)
        if not removed:
            return self
        self.profiles = [p for p in self.profiles if p not in removed]
        saved = await self.save()
        await self.refresh_shown(keys_of(removed))
        return saved

    def lists(self, channel: str, address: str) -> list[ContactProfile]:
        """Their profiles that are this account, however the address is written."""
        key = key_of(channel, address)
        return [p for p in self.profiles if p.channel == channel and key_of(p.channel, p.address) == key]

    def list_account(self, account: ContactProfile) -> bool:
        """Put ``account`` on their card, in memory. False when it is there already."""
        if self.lists(account.channel, account.address):
            return False
        self.profiles = [*self.profiles, account]
        return True

    async def accounts_added(self, accounts: list[ContactProfile]) -> None:
        """What follows in the stream inbox when ``accounts`` joined this person."""
        from flow_sdk import stream_inbox  # noqa: PLC0415
        from flow_sdk.stream_inbox.trust import release_contacts  # noqa: PLC0415

        await release_contacts([self])
        stream_inbox.touch("contact-accounts")
        await self.refresh_shown(keys_of(accounts))

    @staticmethod
    async def refresh_shown(keys: set[str]) -> None:
        """Who ``keys`` name, or what they are called, changed: the stream inbox's rows and the titles of their calls
        follow. Every other name is looked up when it is shown."""
        from flow_sdk.builtin.agent_calls import retitle_calls  # noqa: PLC0415
        from flow_sdk.stream_inbox.trust import restamp_people  # noqa: PLC0415

        await restamp_people(keys)
        await retitle_calls(keys)

    async def conversations(self, limit: int | None = None) -> list:
        """Where the user and this person talk, on every channel, newest first."""
        from flow_sdk.contacts.talks import conversations_with  # noqa: PLC0415

        return await conversations_with(self.person_keys, limit)

    async def set_trusted(self, trusted: bool) -> "User":
        """The user trusts this contact, or stops. Trusting lets the messages held from them run, and
        lifts a block."""
        await self._judge([self], trusted=bool(trusted), blocked=self.blocked and not trusted)
        return self

    async def set_blocked(self, blocked: bool) -> "User":
        """The user blocks this contact, or stops. A blocked contact is not trusted, and the conversations
        only blocked contacts wrote in leave the stream inbox."""
        await self._judge([self], trusted=self.trusted and not blocked, blocked=bool(blocked))
        return self

    @classmethod
    async def trust_senders(cls, senders: list[tuple]) -> list["User"]:
        """The user trusts whoever wrote under each (sender, name): each becomes a trusted contact (added
        when new), and everything held from them runs. Answers the contacts; a sender naming nobody is skipped.
        A contact who is no Flowpad user starts the matcher (``contacts.match``): who in the book they are."""
        from flow_sdk.contacts.match import start_match  # noqa: PLC0415

        contacts = await cls._judge(await cls._contacts_for(senders, list_accounts=True), trusted=True, blocked=False)
        for contact in contacts:
            if not (contact.user_id or contact.is_local):
                try:
                    await start_match(contact)
                except LookupError as exc:  # no matcher block on this Flowpad: trust stands without it
                    logging.info("contact match not started: %s", exc)
        return contacts

    @classmethod
    async def block_senders(cls, senders: list[tuple]) -> list["User"]:
        """``trust_senders``, to block them. The user does not block themself."""
        contacts = await cls._contacts_for(senders)
        return await cls._judge([c for c in contacts if not c.is_local], trusted=False, blocked=True)

    @classmethod
    async def _contacts_for(cls, senders: list[tuple], *, list_accounts: bool = False) -> list["User"]:
        """The contacts behind ``senders``, each once. ``list_accounts``: an account their card does not list yet (a
        contact's WhatsApp number, seen on a call) goes on it."""
        found: dict[str, User] = {}
        for sender, name in senders:
            contact = await cls.contact_for_sender(sender, name)
            if contact is None:
                continue
            contact = found.setdefault(str(contact.id), contact)
            if list_accounts and sender.channel and not contact.holds(sender.channel, sender.address):
                contact.list_account(ContactProfile(channel=sender.channel, address=sender.address, name=name or None))
                await contact.save()
        return list(found.values())

    @classmethod
    async def _judge(cls, contacts: list["User"], *, trusted: bool, blocked: bool) -> list["User"]:
        """The one writer of ``trusted`` and ``blocked`` (never both), and of what follows from them in the
        stream inbox: one pass for all the contacts."""
        from flow_sdk import stream_inbox  # noqa: PLC0415
        from flow_sdk.stream_inbox.trust import release_contacts, restamp_people  # noqa: PLC0415

        block_moved = [contact for contact in contacts if contact.blocked != blocked]
        for contact in contacts:
            if (contact.trusted, contact.blocked) != (trusted, blocked):
                contact.trusted, contact.blocked = trusted, blocked
                await contact.save()
        if trusted:
            await release_contacts(contacts)
        await restamp_people({key for contact in block_moved for key in contact.person_keys})
        stream_inbox.touch("contacts-judged")  # a trusted person's unread message needs the user
        return contacts

    def is_same_person(self, other: "User") -> bool:
        """Whether two rows are one person: they share a key and are not two Flowpad accounts. A phone number is a
        weaker sign (a caller can claim it), so alone it joins only rows the user treats alike."""
        if self.user_id and other.user_id and self.user_id != other.user_id:
            return False
        shared = set(self.person_keys) & set(other.person_keys)
        alike = self.is_local or (self.trusted, self.blocked) == (other.trusted, other.blocked)
        return any(alike or not is_phone(key) for key in shared)

    def duplicates(self, rows: list["User"]) -> list["User"]:
        """The other rows of this same person among ``rows``."""
        return [row for row in rows if row.id != self.id and not row.uname and self.is_same_person(row)]

    def take(self, other: "User") -> None:
        """What ``other``, this same person, holds, added here in memory. A block wins over trust; a second email
        stays, as an account of theirs."""
        second = [ContactProfile(channel="email", address=other.email)] if other.email and self.email else []
        for account in (*other.profiles, *second):
            if account.address != self.email:
                self.list_account(account)
        for field in ("email", "user_id", "name", "picture"):
            setattr(self, field, getattr(self, field) or getattr(other, field))
        self.blocked = not self.is_local and (self.blocked or other.blocked)
        self.trusted = not self.blocked and (self.trusted or other.trusted)
        self.match_refused = list(dict.fromkeys((*self.match_refused, *other.match_refused)))
        self.linked_at = {**other.linked_at, **self.linked_at}
        if self.match_candidate == other.id:
            self.match_candidate, self.match_reasons = None, []

    async def absorb(self, others: list["User"]) -> "User":
        """``others`` are this same person: what their rows hold moves here, and they go, on this computer only."""
        from flow_sdk.core.entity.entity_model import mirror_delete  # noqa: PLC0415
        from flow_sdk.db import get_db_driver  # noqa: PLC0415

        for other in others:
            self.take(other)
        # The email is unique: the other row lets go of it first.
        async with get_db_driver().write_transaction():
            with mirror_delete():
                for other in others:
                    await other.delete()
            return await self.save()

    @classmethod
    async def upsert_contact(
        cls,
        *,
        user_id: str | None = None,
        email: str | None = None,
        name: str | None = None,
        picture: str | None = None,
        remote: bool = False,
        profile: ContactProfile | None = None,
    ) -> "User | None":
        """The single writer into the address book.

        Find the person by any of what is given (``holding``) and add what their row does not have yet: email,
        user_id, profile; ``name`` and ``picture`` follow what was seen last. When the person turns out to sit in
        more than one row, the others are folded into the first (``absorb``). Nobody found: a new contact. Saves only
        what changed. Returns the contact, or None when there is no usable identity at all.
        """
        from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
        from flow_sdk.builtin.agent_calls import retitle_calls  # noqa: PLC0415
        from flow_sdk.db import get_db_driver  # noqa: PLC0415

        email = normalize_email(email)
        user_id = (user_id or "").strip() or None
        name = (name or "").strip() or None
        picture = (picture or "").strip() or None
        if not email and not user_id and profile is None:
            return None
        if profile is not None and not email and "@" in profile.address:
            email = normalize_email(profile.address)

        accounts = [profile] if profile is not None else []
        # The look and the write are one step: whoever learns the same person at this moment waits, then finds this row.
        async with get_db_driver().write_transaction():
            rows = await cls.holding({email_key(email), user_key(user_id), *keys_of(accounts)})
            if not rows:
                return await cls(
                    id=mint_uuid(),
                    email=email,
                    user_id=user_id,
                    name=name,
                    picture=picture,
                    remote=remote,
                    profiles=accounts,
                ).save()

            existing = rows[0]
            before = existing.model_copy()
            # An email and a hub id are stable: set when absent, never replaced.
            existing.email = existing.email or email
            if user_id != existing.id:
                existing.user_id = existing.user_id or user_id
            duplicates = existing.duplicates(rows)
            existing.name = name or existing.name
            existing.picture = picture or existing.picture
            for account in accounts:
                existing.list_account(account)
            if duplicates:
                existing = await existing.absorb(duplicates)
            elif existing != before:
                existing = await existing.save()
        if duplicates:
            await existing.accounts_added(existing.profiles)
        elif before.name != existing.name:
            await retitle_calls(set(existing.person_keys))
        return existing

    async def migrate_visitor_to_user(self, visitor_typeid: TypeId):
        try:
            visitor = await Visitor.get_by_typeid(visitor_typeid)
            if not visitor:
                return
            await self.attach_child(visitor.typeid)
            await visitor.save()
            children = await visitor.get_children()
            for child in children:
                await self.attach_child(child.value)
                await visitor.detach_child(child.value.typeid)
                # the chat belongs to the user now, we don't want it to be available to random visitors
                child.value.visitor_roles = []
                await child.value.save()
        except Exception as e:
            logging.error(f"Error migrating visitor to user: {e}")

    async def generate_api_key(
        self,
        name: str,
        description: Optional[str] = None,
        expires_in_days: Optional[int] = None,
    ) -> tuple[str, "ApiKey"]:
        """
        Generate a new API key for this user.

        Architecture:
        - Creates ApiKey entity with double SHA256 hash
        - Full key is returned ONCE and never stored (hash is sufficient for auth)
        - No EnvVar or SOD storage needed

        Args:
            name: Friendly name for the key
            description: Optional description (stored in ApiKey entity)
            expires_in_days: Optional expiration in days

        Returns:
            tuple: (full_key, api_key_entity)
                - full_key: The complete API key (shown once, never stored)
                - api_key_entity: The created ApiKey entity

        Raises:
            HTTPException: If API key with the same name already exists for this user
        """
        from flow_sdk.builtin.api_key import ApiKey, generate_api_key

        # Check for duplicate name
        existing_keys = await ApiKey.get_all_for_entity(self.typeid)
        for key in existing_keys:
            if key.name == name and key.is_active:
                raise HTTPException(status_code=400, detail=f"API key with name '{name}' already exists")

        # Generate API key value
        env = "test" if hasattr(self, "test_mode") else "live"
        full_key, _ = generate_api_key(env)

        # Compute hash of full key for secure lookup
        key_hash = ApiKey.hash_key(full_key)

        # Calculate expiration
        expires_at = None
        if expires_in_days:
            expires_at = datetime.now(UTC) + timedelta(days=expires_in_days)

        # Create ApiKey entity with hash (full key is never stored)
        api_key_entity = ApiKey(
            name=name,
            api_key_hash=key_hash,
            bind_typeid=str(self.typeid),
            expires_at=expires_at,
            last_used_at=None,
            is_active=True,
        )
        await api_key_entity.save()

        return full_key, api_key_entity
