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
from pydantic import field_validator, model_validator

from flow_sdk.api.api_types.api_field import APIField, EntityField, Sharing
from flow_sdk.builtin.visitor import Visitor
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile, fold_address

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


def flags_of_labels(labels) -> dict[str, bool]:
    """The two flags a legacy user ``labels`` list carried."""
    labels = labels or ()
    return {"desktop": "--user-type--.desktop" in labels, "name_overridden": "--user--.name-overridden" in labels}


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
    # local desktop user leaves this None (its own ``id`` is authoritative).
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
    #: How this contact is reached on each channel. The user adds them; nothing is copied from a channel.
    #: PRIVATE: third parties' addresses, a fact of this machine.
    profiles: list[ContactProfile] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    #: The user trusts this contact: their messages may be classified and may start automations.
    #: PRIVATE and set only by the user (``set_trusted``); nobody starts trusted.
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
    #: When each profile was linked onto this contact by a match, by ``channel:address``: the card's "New".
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

    @model_validator(mode="before")
    @classmethod
    def _flags_from_labels(cls, data):
        """A user row written before these two flags existed carried them as ``labels`` markers."""
        if isinstance(data, dict) and "labels" in data:
            data = dict(data)
            for flag, held in flags_of_labels(data.pop("labels")).items():
                data[flag] = bool(data.get(flag)) or held
        return data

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

    def identity_tokens(self) -> set[str]:
        """The lowercased identity tokens a participant may match this contact
        by: email, the local entity id, and the foreign hub ``user_id``. The
        single place the "which strings identify this contact" rule lives —
        reused by the address-book scan's participant matcher."""
        tokens: set[str] = set()
        for raw in (self.email, self.id, self.user_id):
            if isinstance(raw, str) and raw.strip():
                tokens.add(raw.strip().lower())
        return tokens

    @classmethod
    async def get_by_identity(
        cls, user_id: str | None = None, email: str | None = None
    ) -> "User | None":
        """Resolve an existing contact by any identity axis.

        Match order mirrors the frontend ``participantKey`` precedence:
        email (the ``_unique`` key) first, then ``user_id`` — where ``user_id``
        may be either the foreign hub id we stored on ``User.user_id`` OR (for
        local-origin participants) the local entity ``id``. Returns the first
        match, or None. A person not yet folded into one row (``_same_person_rows``)
        resolves to the row ``upsert_contact`` keeps, never to an error.
        """
        rows = await cls._same_person_rows((user_id or "").strip() or None, normalize_email(email))
        return rows[0] if rows else None

    @classmethod
    async def find_by_profile(cls, channel: str, address: str) -> "User | None":
        """The contact holding ``address`` on ``channel`` — the lookup on a profile's natural key."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        folded = fold_address(address)
        if not channel or not folded:
            return None
        # LIKE narrows the scan to rows naming the address; ``is_same`` decides.
        rows = await cls.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.LIKE, operands=["profiles", f"%{folded}%"])))
        return next((row for row in rows or [] if row.has_profile(channel, folded)), None)

    def has_profile(self, channel: str, address: str) -> bool:
        return any(p.is_same(channel, address) for p in self.profiles)

    def is_sender(self, sender) -> bool:
        """Whether this contact is who ``sender`` names — ``find_for_sender``'s rule, on a row already in hand."""
        from flow_sdk.schema.data_spec.message_sender_spec import SenderKind  # noqa: PLC0415

        if sender is None:
            return False
        if sender.kind is SenderKind.USER:
            return bool(sender.id) and sender.id in (self.user_id, str(self.id))
        if sender.kind is not SenderKind.EXTERNAL or not sender.address:
            return False
        return self.has_profile(sender.channel, sender.address) or (
            "@" in sender.address and bool(self.email) and self.email == normalize_email(sender.address))

    @classmethod
    async def contact_for_sender(cls, sender, name: str | None = None) -> "User | None":
        """The contact who wrote a message, added to the address book when new; None when it names nobody."""
        from flow_sdk.schema.data_spec.message_sender_spec import SenderKind  # noqa: PLC0415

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
        """The contact who wrote a message, from its typed ``MessageSender``; None for an agent or a stranger.
        A person is matched by hub id; somebody on a channel by a profile, or by their email."""
        from flow_sdk.schema.data_spec.message_sender_spec import SenderKind  # noqa: PLC0415

        if sender is None:
            return None
        if sender.kind is SenderKind.USER:
            return await cls.get_by_identity(user_id=sender.id)
        if sender.kind is SenderKind.EXTERNAL:
            found = await cls.find_by_profile(sender.channel, sender.address)
            if found is None and "@" in sender.address:
                found = await cls.get_by_identity(email=sender.address)
            return found
        return None

    @classmethod
    async def sender_trusted(cls, sender) -> bool:
        """THE trust verdict on a message's sender: a contact the user marked trusted. Every consumer asks here."""
        contact = await cls.find_for_sender(sender)
        return bool(contact is not None and contact.trusted)

    @classmethod
    async def sender_blocked(cls, sender) -> bool:
        """Whether a message's sender is a contact the user blocked."""
        contact = await cls.find_for_sender(sender)
        return bool(contact is not None and contact.blocked)

    async def add_profile(self, channel: str, address: str, name: str | None = None) -> "User":
        """The user adds a way to reach this contact. Idempotent on ``(channel, address)``."""
        channel, address = (channel or "").strip(), (address or "").strip()
        if not channel or not address:
            raise ValueError("A profile needs a channel and an address.")
        if self.has_profile(channel, address):
            return self
        self.profiles = [*self.profiles, ContactProfile(channel=channel, address=address, name=(name or "").strip() or None)]
        return await self.save()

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

        contacts = await cls._judge(await cls._contacts_for(senders), trusted=True, blocked=False)
        for contact in contacts:
            if not contact.user_id:
                try:
                    await start_match(contact)
                except LookupError as exc:  # no matcher block on this Flowpad: trust stands without it
                    logging.info("contact match not started: %s", exc)
        return contacts

    @classmethod
    async def block_senders(cls, senders: list[tuple]) -> list["User"]:
        """``trust_senders``, to block them."""
        return await cls._judge(await cls._contacts_for(senders), trusted=False, blocked=True)

    @classmethod
    async def _contacts_for(cls, senders: list[tuple]) -> list["User"]:
        contacts = [await cls.contact_for_sender(sender, name) for sender, name in senders]
        return [contact for contact in contacts if contact is not None]

    @classmethod
    async def _judge(cls, contacts: list["User"], *, trusted: bool, blocked: bool) -> list["User"]:
        """The one writer of ``trusted`` and ``blocked`` (never both), and of what follows from them in the
        stream inbox: one pass for all the contacts."""
        from flow_sdk.stream_inbox.trust import release_contacts, restamp_contacts  # noqa: PLC0415

        block_moved = [contact for contact in contacts if contact.blocked != blocked]
        for contact in contacts:
            if (contact.trusted, contact.blocked) != (trusted, blocked):
                contact.trusted, contact.blocked = trusted, blocked
                await contact.save()
        if trusted and contacts:
            await release_contacts(contacts)
        if block_moved:
            await restamp_contacts(block_moved)
        return contacts

    @classmethod
    async def _same_person_rows(cls, user_id: str | None, email: str | None) -> list["User"]:
        """Every address-book row that is this person, the one to keep first.

        A person is learned on two axes that may arrive separately (a roster
        gives a hub id, a bundle sender gives an email), so one person can sit
        in two rows until a sighting carries both. Order: the email row, then
        every row holding the hub id, then the row whose local id IS the id.
        """
        found: dict[str, User] = {}
        if email:
            for row in await cls.get_all({"email": email}):
                found.setdefault(row.id, row)
        if user_id:
            for row in await cls.get_all({"user_id": user_id}):
                found.setdefault(row.id, row)
            local = await cls.get_one({"id": user_id})
            if local:
                found.setdefault(local.id, local)
        return list(found.values())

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

        Find the person's rows by email and by user_id; backfill any
        missing-or-changed field (email, user_id, name, picture) and save only
        when something changed (idempotent). When the person turns out to sit
        in more than one row, the extra rows are folded into the first and
        deleted. No match → create a contact. Returns the contact, or None when
        there is no usable identity at all.
        """
        email = normalize_email(email)
        user_id = (user_id or "").strip() or None
        name = (name or "").strip() or None
        picture = (picture or "").strip() or None
        if not email and not user_id and profile is None:
            return None
        if profile is not None and not email and "@" in profile.address:
            email = normalize_email(profile.address)

        rows = await cls._same_person_rows(user_id, email)
        if not rows and profile is not None:
            held = await cls.find_by_profile(profile.channel, profile.address)
            rows = [held] if held is not None else []
        if not rows:
            from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415

            contact = cls(
                id=mint_uuid(),
                email=email,
                user_id=user_id,
                name=name,
                picture=picture,
                remote=remote,
                profiles=[profile] if profile is not None else [],
            )
            try:
                return await contact.save()
            except HTTPException as exc:
                # Another conversation may have learned this address between lookup
                # and insert. Merge into its row, preserving any extra roster data.
                if exc.status_code != 409 or not email:
                    raise
                rows = await cls._same_person_rows(user_id, email)
                if not rows or rows[0].email != email:
                    raise

        existing = rows[0]
        # A second row is the same person only when it holds the same hub id
        # as the kept row. The desktop's own user row is never folded away.
        hub_id = existing.user_id or user_id
        duplicates = [
            row for row in rows[1:] if hub_id and row.user_id == hub_id and not row.uname
        ]
        changed = False
        # Backfill only what's missing/newly-known — never clobber an
        # existing value with an empty one; email/user_id are stable keys so
        # only set them when absent.
        for row in duplicates:
            email = email or normalize_email(row.email)
            name = name or row.name
            picture = picture or row.picture
        if email and not existing.email:
            existing.email = email
            changed = True
        if user_id and not existing.user_id and existing.id != user_id:
            existing.user_id = user_id
            changed = True
        if name and existing.name != name:
            existing.name = name
            changed = True
        if picture and existing.picture != picture:
            existing.picture = picture
            changed = True
        for row in duplicates:
            await row.delete()
        if profile is not None and not existing.has_profile(profile.channel, profile.address):
            existing.profiles = [*existing.profiles, profile]
            changed = True
        if changed:
            return await existing.save()
        return existing

    @classmethod
    async def get_or_create_by_email(cls, email: str, name: str | None = None) -> "User":
        """Back-compat thin wrapper over :meth:`upsert_contact` (email-keyed)."""
        contact = await cls.upsert_contact(email=email, name=name)
        # upsert_contact only returns None when neither email nor user_id is
        # given; callers here always pass an email, so this is non-None.
        assert contact is not None
        return contact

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
