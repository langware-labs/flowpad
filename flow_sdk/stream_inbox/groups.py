"""Page the local user's Stream Inbox by conversation group, before hydrating visible rows."""

import json
from datetime import datetime
from typing import Literal

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.orm import aliased

from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.builtin.conversation import Conversation, ConversationKind
from flow_sdk.builtin.conversation_channel import FLOWPAD
from flow_sdk.db import session
from flow_sdk.db.drivers.sqlite.connection import EntitySchema
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.utils.serialization import iso_to_utc

PAGE_SIZE = 100


class StreamInboxGroup(DataSpec):
    spec_kind = "stream_inbox.group"

    id: str
    recency: datetime
    matches: bool
    count: int
    children: list[str]
    #: A matching child is unread: the parent row reads as unread while one is.
    unread: bool = False

    @classmethod
    def from_row(cls, row):
        # Stored UTC timestamps sort lexically. Keep the same id tie-break as the groups.
        times = json.loads(row.children) if row.children else {}
        return cls(
            id=row.id,
            recency=iso_to_utc(row.recency),
            matches=row.matches,
            count=row.child_count,
            unread=bool(row.child_unread),
            children=sorted(sorted(times), key=times.__getitem__, reverse=True),
        )


def _cursor(row) -> str:
    return f"{iso_to_utc(row.recency).isoformat()}|{row.id}"


class StreamInboxPage(DataSpec):
    spec_kind = "stream_inbox.page"

    groups: list[StreamInboxGroup]
    older: str | None
    newer: str | None
    has_older: bool
    source_before: datetime | None


class StreamInboxGroupRequest(DataSpec):
    """Group a conversation under another, move it, or take it out (no parent)."""

    spec_kind = "stream_inbox.group_request"

    conversation_id: str
    parent_conversation_id: str | None = None


class StreamInboxQuery(DataSpec):
    spec_kind = "stream_inbox.query"

    view: Literal["all", "unread", "archived", "starred", "invites"] = "all"
    among: list[str] | None = None
    source_ids: list[str] = []
    channels: list[str] = []
    since: datetime | None = None
    before: str | None = None
    expanded: list[str] = []

    def _matching(self, owner: str):
        """Join the parent on ownership and liveness only. A child can match without its parent."""
        row, parent = EntitySchema, aliased(EntitySchema)

        def field(name):
            return func.json_extract(row.data, f"$.{name}")

        def local(entity):
            value = func.json_extract(entity.data, "$.owner")
            return or_(value.is_(None), value == owner)

        def visible(entity):
            return and_(
                func.json_extract(entity.data, "$.deleted_at").is_(None),
                func.coalesce(func.json_extract(entity.data, "$.system"), 0) == 0,
            )

        # Same scope as in_stream_inbox_of. An agent's ticket can be listed, never used for nesting.
        local_row = local(row)
        filters = [
            row.type == Conversation.get_type(),
            visible(row),
            or_(local_row, field("kind") == ConversationKind.HELPDESK),
        ]
        if self.channels or self.source_ids:
            source, channel = field("channel_source_id"), field("channel")
            selected = [source.in_(self.source_ids), channel.in_(self.channels)]
            if FLOWPAD.name in self.channels:
                selected.append(and_(source.is_(None), channel.is_(None)))
            filters.append(or_(*selected))

        # As in the flat list, search and favorites span the archive.
        if self.among is not None or self.view == "starred":
            filters.append(row.id.in_(self.among or []))
        elif self.view == "invites":
            filters.append(field("carries_invite") == 1)
        else:
            filters.append(func.coalesce(field("archived"), 0) == int(self.view == "archived"))
            filters.append(func.coalesce(field("blocked"), 0) == 0)
            if self.view == "unread":
                filters.append(field("is_unread") == 1)

        at = func.coalesce(row.updated_date, row.created_date, datetime.min)
        if self.since:
            filters.append(at >= self.since)
        return (
            select(
                row.id,
                at.label("at"),
                func.coalesce(parent.id, row.id).label("root"),
                func.coalesce(field("is_unread"), 0).label("unread"),
            )
            .outerjoin(
                parent,
                and_(
                    parent.id == field("parent_conversation_id"),
                    parent.type == row.type,
                    local_row,
                    local(parent),
                    visible(parent),
                ),
            )
            .where(*filters)
            .cte("matching")
        )

    async def root_ids(self, owner: str, *, exclude: str | None = None, limit: int = PAGE_SIZE) -> list[str]:
        """The conversations this query lists that are not grouped under another, newest first."""
        m = self._matching(owner).c
        listed = select(m.id).where(m.id == m.root, m.id != exclude).order_by(m.at.desc()).limit(limit)
        async with session(write=False) as db:
            return [row.id for row in (await db.execute(listed)).all()]

    async def page(self, owner: str) -> StreamInboxPage:
        # Older bookmarks hold just an ISO time. A group's id breaks ties without rounding away
        # microseconds, while source history still gets only the time.
        timestamp, sep, root = (self.before or "").partition("|")
        before = iso_to_utc(timestamp)
        if self.before and (before is None or (sep and not is_valid_entity_id(root))):
            raise ValueError("Invalid page boundary")

        m = self._matching(owner).c
        # Only expanded groups need child ids. Aggregate those in the same scan as their counts.
        children = literal(None)
        if self.expanded:
            children = func.json_group_object(m.id, m.at).filter(m.id != m.root, m.root.in_(self.expanded))
        groups = (
            select(
                m.root.label("id"),
                func.max(m.at).label("recency"),
                func.max(m.id == m.root).label("matches"),
                func.count().filter(m.id != m.root).label("child_count"),
                func.coalesce(func.max(m.unread).filter(m.id != m.root), 0).label("child_unread"),
                children.label("children"),
            )
            .group_by(m.root)
            .cte("groups")
        )
        g = groups.c
        page = select(groups).order_by(g.recency.desc(), g.id)
        if before:
            after = g.recency < before
            if root:
                after = or_(after, and_(g.recency == before, g.id > root))
            # Include the Newer boundary (one row beyond the preceding page) in this snapshot.
            above = select(g.id).where(~after).order_by(g.recency, g.id.desc()).offset(PAGE_SIZE).limit(1)
            page = page.add_columns((~after).label("boundary")).where(or_(after, g.id == above.scalar_subquery()))
        async with session(write=False) as db:
            rows = (await db.execute(page.limit(PAGE_SIZE + (2 if before else 1)))).all()

        bound = rows.pop(0) if before and rows and rows[0].boundary else None
        visible = [StreamInboxGroup.from_row(row) for row in rows[:PAGE_SIZE]]
        return StreamInboxPage(
            groups=visible,
            older=_cursor(visible[-1]) if visible else None,
            newer=_cursor(bound) if bound else None,
            has_older=len(rows) > PAGE_SIZE,
            source_before=visible[-1].recency if visible else before,
        )
