"""Answering an invitation on a calendar source, and keeping an answer its calendar did not take.

A refused answer is never lost: it is held on the source (``DataSource.held_answers``) with why, and goes by itself
after the next pass that reads the calendar again (``send_held_answers``), unless something newer was said meanwhile."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
from flow_sdk.schema.data_spec.held_answer_spec import HeldAnswerSpec
from flow_sdk.sources.values.items import CalendarAnswer, CalendarStatus
from flow_sdk.utils.loop_locks import keyed_loop_lock, new_registry

if TYPE_CHECKING:
    from flow_sdk.builtin.source_item import SourceItem

logger = logging.getLogger(__name__)

#: One sending of a source's held answers at a time, so none goes twice.
_SENDING = new_registry()


class SourceAnswers:
    """A calendar source's answers."""

    async def answer_item(self, item_id: str, answer: str, *, whole_series: bool = False) -> dict:
        """Answer an invitation on this calendar, at the provider (as ``update_item``): ``accepted``, ``maybe`` or
        ``declined`` (``CalendarAnswer``). The entry as it then is is kept here at once. ``whole_series``: the
        answer is for every occurrence of the repeating meeting the entry is one of, and each says so at once.

        One the provider did not take is held, and its error raised."""
        from flow_sdk.sources.errors import SourceError  # noqa: PLC0415
        from flow_sdk.sources.protocols import EntryAnswering  # noqa: PLC0415

        given = CalendarAnswer(answer)
        if given is CalendarAnswer.NONE:
            raise ValueError("an answer is accepted, maybe or declined")
        origin = await self._item_origin(item_id)
        try:
            async with await self._writable("answer", EntryAnswering) as live:
                written = await live.source.answer_entry(origin, given, whole_series=whole_series)
        except SourceError as exc:
            await self._hold_answer(item_id, given, exc, whole_series=whole_series)
            raise
        kept = await self._record(written, "answered")
        await self.drop_answer(item_id)
        if whole_series:
            await self.sync()  # the other occurrences are entries too: a pass reads each as the provider now has it
        return kept

    async def drop_answer(self, item_id: str) -> None:
        """Forget the answer held for the entry ``item_id``: it was given, or the person took it back."""
        await self.reload_runtime("held_answers")
        kept = [held for held in self.held_answers if held.item_id != item_id]
        if len(kept) != len(self.held_answers):
            self.held_answers = kept
            await self.save_runtime("held_answers")

    async def send_held_answers(self) -> None:
        """Send what is held, now that this calendar was just read again. An answer that has nothing left to answer
        is dropped; one still refused stays held. Never raises."""
        lock = keyed_loop_lock(_SENDING, str(self.id))
        if lock.locked():
            return  # they are being sent: this pass is the one an answer for a whole series asked for
        async with lock:
            await self.reload_runtime("held_answers")
            for held in list(self.held_answers):
                try:
                    entry = await self._still_to_answer(held)
                    if entry is None:
                        await self.drop_answer(held.item_id)
                    elif held.sends_itself:
                        await self.answer_item(str(entry.id), held.answer, whole_series=bool(held.series))
                        if str(entry.id) != held.item_id:
                            await self.drop_answer(held.item_id)
                except Exception as exc:  # noqa: BLE001 — held again with its reason, or as it was
                    logger.info("held answer of source %s not sent: %s", self.id, exc)

    async def _hold_answer(self, item_id: str, answer: CalendarAnswer, exc: Exception, *, whole_series: bool) -> None:
        """Keep an answer the provider did not take. A refused sign-in is the whole source's: it says so at once,
        as its next read would."""
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
        from flow_sdk.ingest.health import ERROR_DETAIL_MAX, classify  # noqa: PLC0415
        from flow_sdk.ingest.sync import record_failure  # noqa: PLC0415
        from flow_sdk.sources.errors import AccessDenied, SignInRefused, is_transient  # noqa: PLC0415

        item = await SourceItem.get_one({"id": item_id, "data_source_id": self.id})
        now = datetime.now(timezone.utc)
        _, code, detail = classify(exc)
        held = HeldAnswerSpec(
            item_id=item_id,
            series=getattr(item.data, "series", "") if whole_series else "",
            answer=answer,
            was=getattr(item.data, "my_answer", None) or CalendarAnswer.NONE,
            title=item.name or "",
            at=now,
            code=code,
            detail=detail[:ERROR_DETAIL_MAX],
            sends_itself=isinstance(exc, AccessDenied) or is_transient(exc),
        )
        await self.reload_runtime()
        self.held_answers = [h for h in self.held_answers if h.about != held.about] + [held]
        if isinstance(exc, SignInRefused):
            await record_failure(self, exc, now)
        else:
            await self.save_runtime("held_answers")

    async def _still_to_answer(self, held: HeldAnswerSpec) -> "Optional[SourceItem]":
        """The entry ``held`` is still for: on the calendar, not called off, not over, and not answered in another
        way since. Of a repeating meeting, its first such date."""
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

        match = [ExpressionNode(op=QueryOp.EQ, operands=["data_source_id", str(self.id)])]
        if held.series:
            match.append(ExpressionNode(op=QueryOp.EQ, operands=["data.series", held.series]))
        else:
            match.append(ExpressionNode(op=QueryOp.EQ, operands=["id", held.item_id]))
        rows = await SourceItem.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.AND, operands=match))) or []
        now = datetime.now(timezone.utc)
        waiting = [
            row
            for row in rows
            if row.data.end > now
            and row.data.status is not CalendarStatus.CANCELLED
            and (row.data.my_answer or CalendarAnswer.NONE) is held.was
        ]
        return min(waiting, key=lambda row: row.data.start, default=None)


__all__ = ["SourceAnswers"]
