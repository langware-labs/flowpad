"""The rows the unread formula reads, as stored fields instead of entities.

A recount reads every conversation and at least the newest message of each. As entities that is thousands of
Pydantic objects built on the event loop for one changed message; the formula reads a few plain fields of each.
What loading an entity changes in those fields is done here by the entity's own code, so a row and its entity
give the formula the same answer.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from functools import cached_property
from typing import ClassVar, Optional, Sequence

from pydantic import TypeAdapter

from flow_sdk.builtin.conversation import Conversation, MessageRef
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.user import normalize_roster
from flow_sdk.schema.data_spec.guest_message_spec import TicketEventRef
from flow_sdk.schema.data_spec.message_sender_spec import MessageSender
from flow_sdk.tags.grammar import to_tags

logger = logging.getLogger(__name__)

_DATETIME = TypeAdapter(datetime)


def _json(value):
    """A stored object or list, which SQLite hands over as JSON text; any other value as it is."""
    try:
        return json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return value


class _Row:
    """One stored row: the ``fields`` as attributes, None where the row has none."""

    entity: ClassVar[type]
    fields: ClassVar[tuple[str, ...]]

    def __init__(self, stored: dict):
        self.__dict__.update(stored)

    @classmethod
    async def read(cls, ids: Optional[Sequence[str]] = None) -> list:
        """Every row of the type, or the ones named by ``ids``. A row that does not parse is left out with one
        warning, as from a list of entities."""
        rows, skipped = [], []
        for stored in await cls.entity.get_all_rows(cls.fields, ids):
            try:
                rows.append(cls(stored))
            except Exception as exc:  # noqa: BLE001 — the row is data; failing to read it is its own
                skipped.append(f"{stored['id']}: {exc}")
        if skipped:
            logger.warning("[stream-inbox] %d unreadable %s left out, first %s", len(skipped), cls.__name__, skipped[0])
        return rows


class ConversationRow(_Row):
    entity = Conversation
    fields = (
        "message_ids", "archived_at", "blocked", "owner", "kind", "channel", "members", "room",
        "is_unread", "unread_count", "archived", "needs_you_message",
    )

    message_refs_newest_first = Conversation.message_refs_newest_first
    latest_message_ref = Conversation.latest_message_ref
    is_archived = Conversation.is_archived
    is_listed = Conversation.is_listed

    def __init__(self, stored: dict):
        super().__init__(stored)
        if self.archived_at is not None:
            self.archived_at = _DATETIME.validate_python(self.archived_at)

    @cached_property
    def _refs(self) -> "list[MessageRef]":
        return Conversation.message_refs(self)

    def message_refs(self) -> "list[MessageRef]":
        """Parsed once per row: one recount asks for them several times."""
        return self._refs

    @property
    def members(self) -> list[dict]:
        """Parsed when asked: only an invited conversation's roster is read."""
        members = _json(self.__dict__["members"])
        return normalize_roster(members if isinstance(members, list) else None)


class MessageRow(_Row):
    entity = FlowMessage
    fields = ("is_read", "delivery_status", "sender", "sender_id", "ticket_event", "tags", "mentions")

    is_draft = FlowMessage.is_draft

    def __init__(self, stored: dict):
        super().__init__(stored)
        # ``sender_id`` stays text even when it reads as JSON; only the typed sender is stored as an object.
        wire = {"sender": _json(self.sender), "sender_id": self.sender_id}
        sender = FlowMessage._lift_sender({k: v for k, v in wire.items() if v is not None}).get("sender")
        self.sender = MessageSender.model_validate(sender) if isinstance(sender, dict) else sender
        event = _json(self.ticket_event)
        self.ticket_event = None if event is None else TicketEventRef.model_validate(event)
        self.tags = to_tags(_json(self.tags))
        self.mentions = _json(self.mentions) or []
