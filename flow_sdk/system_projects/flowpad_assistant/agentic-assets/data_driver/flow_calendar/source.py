"""``FlowCalendarSource`` — a person's own Flowpad events, as a calendar like any other.

**The entries ARE the record.** There is no outside system: an event is made here (``create``), and what a
pass lists is what this source already keeps — so a pull changes nothing, and an entry leaves only when it
is deleted. A pass lists every kept entry, whatever its date, and removes none (``deletes`` is never).

**It writes its own entries**: ``create`` (an event the person makes, or one they were invited to),
``update`` (its fields) and ``answer_entry`` (the person's own answer). It sends nothing: an invitation and its
answers travel as conversation messages (``flow_sdk.stream_inbox.event_invites``).

**A pass reads the answers.** What the invited people answered is in the conversation the invitation was sent
in; a pass sets it on the entry. An arriving conversation message asks for a pass (``bus_topics``), so an answer
shows the moment it lands.

**The identity is the event's id** (its iCalendar UID): the same on the organizer's calendar and on every
invited person's.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, ClassVar, Optional

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.sources.base import CollectionSource
from flow_sdk.sources.capabilities import Arrival, EventCapabilitiesSpec, Link, Seen
from flow_sdk.sources.config import SourceConfig
from flow_sdk.sources.errors import NotFound, Rejected
from flow_sdk.sources.families import EventChannel
from flow_sdk.sources.protocols import EntryAnswering, Mutable
from flow_sdk.sources.values.items import CalendarAnswer, CalendarEntryData, SourceItemSpec
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.query import DataQuery
from flow_sdk.stream_inbox.stream_inbox_on_tag import CONVERSATION_MESSAGE_TAG as ARRIVED_TAG

#: The one container every event of a calendar is in.
EVENTS = "events"


class FlowEventData(CalendarEntryData):
    """A Flowpad event: a calendar entry, plus the conversation its invitation was sent in."""

    spec_kind: ClassVar[str] = "ingest.calendar.entry.flowpad"

    conversation_id: str = ""
    #: The message that carries the invitation: what an answer replies to.
    message_id: str = ""


class FlowCalendarConfig(SourceConfig):
    """Whose events this calendar holds."""

    principal: str


class FlowCalendarSource(EventChannel, CollectionSource, EntryAnswering, Mutable):

    Config = FlowCalendarConfig
    provider = "flow_calendar"
    capabilities = EventCapabilitiesSpec(
        arrival={Arrival.POLL, Arrival.BUS},
        edits=Seen.PUSH,   # the invitation comes again, as a message
        deletes=Seen.NEVER,
        permalink=Link.NONE,
        verify=False,
        picker=False,
        account_key="principal",
        answers=True,
        writes=True,
        repeats=False,
        cancelled=False,
        own_events=True,
    )
    #: An answer to an invitation arrives as a conversation message: pull when one lands.
    bus_topics: ClassVar[tuple[str, ...]] = (ARRIVED_TAG,)

    @classmethod
    def wants(cls, tag: str, data: dict) -> bool:
        return tag == ARRIVED_TAG

    def origin(self, key: str, *within: str) -> CloudOrigin:
        return super().origin(key, *(within or (EVENTS,)))

    # ── read ────────────────────────────────────────────────────────────────
    async def _kept(self) -> dict[str, FlowEventData]:
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

        rows = await SourceItem.get_all({"data_source_id": self.binding.source_id}) or []
        return {str(row.item_key): row.data for row in rows if isinstance(row.data, FlowEventData)}

    async def _scan(self, query: Optional[DataQuery]) -> list[tuple[str, FlowEventData]]:
        return sorted([(key, await self._answered(key, kept)) for key, kept in (await self._kept()).items()])

    async def _answered(self, key: str, kept: FlowEventData) -> FlowEventData:
        """The entry with what its invited people answered so far. The person's own answer is theirs to give
        (``answer_entry``), never read from a message."""
        # An event that is over is not asked about again: a pass reads only the conversations of what is ahead.
        if not kept.conversation_id or kept.end < datetime.now(timezone.utc) or all(p.me for p in kept.attendees):
            return kept
        from flow_sdk.stream_inbox.event_invites import answers_in  # noqa: PLC0415

        answers = await answers_in(kept.conversation_id, key)
        people = tuple(
            p if p.me or p.address.lower() not in answers
            else p.model_copy(update={"answer": CalendarAnswer(answers[p.address.lower()])})
            for p in kept.attendees
        )
        return kept if people == tuple(kept.attendees) else kept.model_copy(update={"attendees": people})

    async def _lookup(self, key: str) -> Optional[FlowEventData]:
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

        row = await SourceItem.find_existing(self.binding.source_id, self.origin(key))
        return row.data if row is not None and isinstance(row.data, FlowEventData) else None

    def _item(self, key: str, raw: FlowEventData) -> SourceItemSpec:
        return SourceItemSpec(origin=self.origin(key), data=raw)

    async def _entry(self, origin: CloudOrigin) -> tuple[str, FlowEventData]:
        key = self._key_of(origin)
        kept = await self._lookup(key)
        if kept is None:
            raise NotFound("This event is no longer on your calendar.")
        return key, kept

    # ── write ───────────────────────────────────────────────────────────────
    async def create(self, data: FlowEventData) -> SourceItemSpec:
        self._require_writable()
        if data.end < data.start:
            raise Rejected("An event ends after it starts.")
        key = data.uid or f"{mint_uuid()}@flowpad"
        return self._item(key, data.model_copy(update={"uid": key}))

    async def update(self, origin: CloudOrigin, changes: dict[str, Any]) -> SourceItemSpec:
        self._require_writable()
        key, kept = await self._entry(origin)
        fields = kept.model_dump()
        unknown = sorted(set(changes) - set(fields))
        if unknown:
            raise Rejected(f"An event has no {', '.join(unknown)}.")
        return self._item(key, FlowEventData.model_validate({**fields, **changes, "uid": key}))

    async def delete(self, origin: CloudOrigin) -> None:
        """Nothing lives outside: the kept entry is the event, and the application removes it."""
        self._require_writable()
        self._key_of(origin)

    async def answer_entry(
        self, target: CloudOrigin, answer: CalendarAnswer, *, whole_series: bool = False
    ) -> SourceItemSpec:
        self._require_writable()
        key, kept = await self._entry(target)
        if kept.my_answer is None:
            raise Rejected("You are not invited to this event, so there is nothing to answer.")
        people = tuple(p.model_copy(update={"answer": answer}) if p.me else p for p in kept.attendees)
        return self._item(key, kept.model_copy(update={"my_answer": answer, "attendees": people}))
