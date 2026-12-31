"""NeedsYouMark — the user put one thing off their "needs you" list: dismissed it, or until later.

The lists themselves are never stored: a message, an event or a task is on its list while it needs the user
(``docs/needs-you.md``). A mark hides ONE of them while its ``basis`` still is what it was when the user pressed:
something new (a message, another time, a change to the task) changes the basis, and the item is back.
A session has no mark: it keeps its own dismissal and reminder (``AgenticProcess.dismiss`` / ``remind``).

A dismissed error is a mark too (``docs/errors.md``), on what is not working: ``<TypeId>/error``.

Local to this instance. Found by ``target``, one mark per target; a mark whose row is gone goes with the next write.
"""

from collections import defaultdict
from datetime import datetime
from typing import ClassVar, Optional

from flow_sdk.api.api_types.api_field import APIField
from flow_sdk.core import Entity
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.types import EntityType


class NeedsYouMark(Entity):
    """One thing the user put off their "needs you" list."""

    type: str = APIField(default=EntityType.NEEDS_YOU_MARK.value)
    target: str = APIField(
        description="What is hidden: the TypeId of a conversation, an invitation, an event's source_item or a task; "
        "for a repeating event <its data source's TypeId>/<series>; for an error <what fails>/error"
    )
    basis: str = APIField(default="", description="What the target was when it was hidden; a mark holds only for that")
    until: Optional[datetime] = APIField(default=None, description="Back at this time (Later); empty: dismissed")

    #: The rows a "needs you" list holds.
    listed_types: ClassVar[frozenset[str]] = frozenset({
        EntityType.CONVERSATION.value, EntityType.INVITATION.value, EntityType.SOURCE_ITEM.value,
        EntityType.DATA_SOURCE.value, EntityType.TASK.value,
    })
    #: What an error is about, beside those: an automation, and a person's own sign-in (``user-<id>/error/…``).
    failing_types: ClassVar[frozenset[str]] = frozenset({EntityType.TRIGGER.value, EntityType.USER.value})

    @property
    def row(self) -> TypeId:
        """The row the target stands on."""
        return TypeId(self.target.partition("/")[0])

    @classmethod
    async def put(cls, target: str, basis: str, until: Optional[datetime] = None) -> "NeedsYouMark":
        """Hide ``target`` as it is now (``basis``), for good or ``until`` a time: its one mark, replaced."""
        mark = next(iter(await cls.get_all({"target": target}) or []), None) or cls(target=target)
        failing = mark.target.partition("/")[2].partition("/")[0] == "error"
        if mark.row.type not in (cls.listed_types | cls.failing_types if failing else cls.listed_types):
            raise ValueError(f"{target!r} is not something that needs you")
        mark.basis, mark.until = basis, until
        await mark.save()
        others = QueryFilter(match=ExpressionNode(op=QueryOp.NE, operands=["target", target]))
        await cls._forget_gone(await cls.get_all(others) or [])
        return mark

    @classmethod
    async def _forget_gone(cls, marks: list["NeedsYouMark"]) -> None:
        """Delete the marks whose row no longer exists."""
        by_type: dict[str, list[NeedsYouMark]] = defaultdict(list)
        for mark in marks:
            by_type[mark.row.type].append(mark)
        for kind, held in by_type.items():
            known = {row["id"] for row in await cls._db.get_all_rows(kind, (), [m.row.id for m in held])}
            for mark in held:
                if mark.row.id not in known:
                    await mark.delete()
