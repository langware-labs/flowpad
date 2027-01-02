"""NeedsYouMark — the user put one thing off their "needs you" list: dismissed it, or until a reminder.

The lists themselves are never stored: a message, an event or a task is on its list while it needs the user
(``docs/needs-you.md``). A mark hides ONE of them while its ``basis`` still is what it was when the user pressed:
something new (a message, another time, a change to the task) changes the basis, and the item is back.
A reminder (``builtin/reminder.py``) brings it back at its time whatever it is then: ``due``, on top of its list, until
the user opens or dismisses it. A session has no mark: it keeps its own dismissal, and its own ``remind_due``.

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
    reminder: Optional[str] = APIField(default=None, description="The id of the reminder that brings it back")
    due: bool = APIField(default=False, description="Its reminder fired: back until opened or dismissed")
    #: Only read: what was put off before a reminder was a trigger.
    until: Optional[datetime] = APIField(default=None, description="Back at this time")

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
    async def of(cls, target: str) -> "NeedsYouMark":
        """The one mark of ``target``, a new one (not saved) when it has none."""
        mark = next(iter(await cls.get_all({"target": target}) or []), None) or cls(target=target)
        failing = mark.target.partition("/")[2].partition("/")[0] == "error"
        if mark.row.type not in (cls.listed_types | cls.failing_types if failing else cls.listed_types):
            raise ValueError(f"{target!r} is not something that needs you")
        return mark

    @classmethod
    async def put(cls, target: str, basis: str) -> "NeedsYouMark":
        """Dismiss ``target`` as it is now (``basis``). A reminder it waits for still brings it back."""
        mark = await cls.of(target)
        await mark.put_off(basis, mark.reminder)
        return mark

    async def put_off(self, basis: str, reminder: Optional[str]) -> None:
        """Hide it as it is now (``basis``), until ``reminder`` fires when there is one."""
        self.basis, self.reminder, self.due, self.until = basis, reminder, False, None
        await self.save()
        others = QueryFilter(match=ExpressionNode(op=QueryOp.NE, operands=["target", self.target]))
        await self._forget_gone(await type(self).get_all(others) or [])

    @classmethod
    async def bring_back(cls, reminder: str) -> None:
        """``reminder`` fired: what it hid is back on its list."""
        for mark in await cls.get_all({"reminder": reminder}) or []:
            mark.due, mark.reminder = True, None
            await mark.save()

    @classmethod
    async def _forget_gone(cls, marks: list["NeedsYouMark"]) -> None:
        """Delete the marks whose row no longer exists, and their reminders."""
        from flow_sdk.builtin import reminder  # noqa: PLC0415

        by_type: dict[str, list[NeedsYouMark]] = defaultdict(list)
        for mark in marks:
            by_type[mark.row.type].append(mark)
        for kind, held in by_type.items():
            known = {row["id"] for row in await cls._db.get_all_rows(kind, (), [m.row.id for m in held])}
            for mark in held:
                if mark.row.id not in known:
                    if mark.reminder:
                        await reminder.cancel(mark.reminder)
                    await mark.delete()
