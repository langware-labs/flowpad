"""``OutlookCalendarSource`` — the events of one Outlook calendar (Microsoft 365, Outlook.com), read through
Microsoft Graph.

**It reads, and answers** (``AccountCalendar``). The one thing it writes is the owner's own answer to an
invitation; the class has no create, update or delete for the application to find.

**A pass lists the window whole** (``EventChannel.window``) through ``calendarView``: repeating events expanded
into their occurrences, every page read before the first item is handed over. A failure on any page raises
instead of looking like a shorter calendar — what a pass does not list leaves the application.

**Every request says how it wants to be answered** (``headers``): ids that stay the same when an event is moved
to another folder, times in UTC, text instead of the HTML a client composed. Graph applies it to that one request
only, so one without it would name the same event differently.

**No request for events names its fields** (``$select``): Graph then leaves out ``uid``, asked for or not, and
``uid`` is the id the invitation itself carries. ``iCalUId`` is Exchange's own encoding of it, one per occurrence.

The token is the machine's Microsoft connection, the one Outlook mail and Teams use; this source asks it for the
calendar permissions only, which a personal Microsoft account grants too.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

from tzlocal.windows_tz import win_tz

from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef
from flow_sdk.sources.account_calendar import AccountCalendar
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.capabilities import Arrival, EventCapabilitiesSpec, Link, Seen
from flow_sdk.sources.values.items import (
    CalendarAnswer,
    CalendarAttendeeSpec,
    CalendarEntryData,
    CalendarStatus,
    SourceItemSpec,
)
from flow_sdk.sources.values.query import DataQuery
from flow_sdk.utils.serialization import iso_to_utc

#: Events per page (Graph takes up to 1000; each carries its whole text), and calendars.
PAGE_LIMIT = 200
CALENDARS_LIMIT = 100
_ANSWERS = {
    "accepted": CalendarAnswer.ACCEPTED,
    "tentativelyAccepted": CalendarAnswer.MAYBE,
    "declined": CalendarAnswer.DECLINED,
}
#: The action that gives an answer, and what the event then says.
_ACTIONS = {
    CalendarAnswer.ACCEPTED: ("accept", "accepted"),
    CalendarAnswer.MAYBE: ("tentativelyAccept", "tentativelyAccepted"),
    CalendarAnswer.DECLINED: ("decline", "declined"),
}


class OutlookCalendarSource(AccountCalendar):

    provider = "outlook_calendar"
    connection = "microsoft"
    service = "Microsoft"
    sign_in = ConnectionRef(provider="microsoft")
    api_base = "https://graph.microsoft.com/v1.0"
    account_path = "me"
    #: Graph has no name for it, only a route of its own.
    main_calendar = "main"
    headers = {"Prefer": 'IdType="ImmutableId", outlook.timezone="UTC", outlook.body-content-type="text"'}
    #: An id Graph never made is refused as a bad request.
    missing_codes = frozenset({"ErrorInvalidIdMalformed"})
    capabilities = EventCapabilitiesSpec(
        arrival={Arrival.POLL},
        edits=Seen.POLL,
        deletes=Seen.POLL,
        permalink=Link.ITEM,
        verify=True,
        picker=True,
        account_key="calendar",
        answers=True,
        writes=False,
        repeats=True,
        cancelled=True,
        own_events=False,
    )

    def __init__(self, binding: SourceBinding) -> None:
        super().__init__(binding)
        #: The calendar itself: its name, and the ``owner`` whose address says who "me" is on an event.
        self._about: Optional[dict] = None

    def _route(self, *parts: str) -> str:
        """A route under the calendar. The main one is the mailbox's own: its view, its events."""
        within = ("me", "calendars", self._picked) if self._picked else ("me",)
        return "/".join(quote(part, safe="") for part in (*within, *parts))

    # ── read ────────────────────────────────────────────────────────────────
    async def _scan(self, query: Optional[DataQuery]) -> list[tuple[str, dict]]:
        since, until = self.window()
        _, events = await asyncio.gather(self._know_calendar(), self._all(self._route("calendarView"), {
            "startDateTime": since.isoformat(),
            "endDateTime": until.isoformat(),
            "$top": str(PAGE_LIMIT),
        }))
        return sorted({str(e["id"]): e for e in events if _shown(e)}.items())

    async def _event(self, key: str) -> Optional[dict]:
        _, event = await asyncio.gather(
            self._know_calendar(), self._call("GET", self._route("events", key))
        )
        return event if _shown(event) else None

    async def _know_calendar(self) -> None:
        if self._about is None:
            self._about = await self._call("GET", self._route() if self._picked else "me/calendar", {"$select": "name,owner"})

    def _item(self, key: str, raw: dict) -> SourceItemSpec:
        start, end = _when(raw.get("start")), _when(raw.get("end"))
        assert start is not None  # ``_shown`` keeps no event without one
        about = self._about or {}
        mine = _my_answer(raw)
        # On any but the account's own calendar the owner is somebody else, and nobody on it is "me".
        me = "" if self._picked else str((about.get("owner") or {}).get("address") or "").casefold()
        people = [p for p in raw.get("attendees") or [] if isinstance(p, dict) and p.get("type") != "resource"]
        organizer = _person(raw["organizer"], me) if raw.get("organizer") else None
        link = str(raw.get("webLink") or "")
        data = CalendarEntryData(
            title=raw.get("subject") or None,
            text=str((raw.get("body") or {}).get("content") or "").strip() or None,
            url=link or None,
            uid=str(raw.get("uid") or ""),
            start=start,
            end=max(end or start, start),
            all_day=bool(raw.get("isAllDay")),
            timezone=_zone(str(raw.get("originalStartTimeZone") or "")),
            organizer=organizer,
            attendees=tuple(_person(p, me, mine, organizer.address if organizer else "") for p in people),
            my_answer=None if self._picked else mine,
            location=str((raw.get("location") or {}).get("displayName") or ""),
            join_url=str((raw.get("onlineMeeting") or {}).get("joinUrl") or raw.get("onlineMeetingUrl") or ""),
            status=CalendarStatus.CANCELLED if raw.get("isCancelled") else CalendarStatus.CONFIRMED,
            calendar=str(about.get("name") or "") if self._picked else "",
            series=str(raw.get("seriesMasterId") or ""),
        )
        return SourceItemSpec(origin=self.origin(key).model_copy(update={"url": link or None}), data=data)

    # ── answer ──────────────────────────────────────────────────────────────
    async def _give(self, key: str, event: dict, answer: CalendarAnswer) -> dict:
        action, said = _ACTIONS[answer]
        await self._call("POST", self._route("events", key, action), payload={"sendResponse": True})
        return {**event, "responseStatus": {"response": said}}

    # ── setup ───────────────────────────────────────────────────────────────
    async def _probe(self) -> None:
        await self._call("GET", self._route("events"), {"$select": "id", "$top": "1"})

    async def _calendars(self) -> list[dict]:
        calendars = await self._all("me/calendars", {"$select": "id,name,isDefaultCalendar", "$top": str(CALENDARS_LIMIT)})
        return [
            {"id": str(c["id"]), "name": str(c.get("name") or c["id"])}
            for c in calendars
            if c.get("id") and not c.get("isDefaultCalendar")
        ]

    async def _all(self, path: str, params: dict[str, str]) -> list[dict]:
        """Every row of a listing, all its pages."""
        page = await self._call("GET", path, params)
        rows = list(page.get("value") or [])
        while more := page.get("@odata.nextLink"):
            page = await self._call("GET", str(more))
            rows += page.get("value") or []
        return rows


# ── helpers ──────────────────────────────────────────────────────────────────


def _shown(event: dict) -> bool:
    return bool(event.get("id")) and _when(event.get("start")) is not None


def _when(value: Any) -> Optional[datetime]:
    """An event's start or end. Asked for in UTC; an all-day event's is its date at midnight."""
    return iso_to_utc(value.get("dateTime")) if isinstance(value, dict) else None


def _my_answer(event: dict) -> Optional[CalendarAnswer]:
    """What the calendar's owner answered; None on an event nobody invited them to."""
    if event.get("isOrganizer") or not event.get("attendees"):
        return None
    return _ANSWERS.get(str((event.get("responseStatus") or {}).get("response") or ""), CalendarAnswer.NONE)


def _person(raw: dict, me: str, mine: Optional[CalendarAnswer] = None, organizer: str = "") -> CalendarAttendeeSpec:
    """One person. The owner's own answer is said on the event, not on their row; the organizer's row says nothing,
    and they are coming."""
    named = raw.get("emailAddress") or {}
    address = str(named.get("address") or "")
    is_me = bool(me) and address.casefold() == me
    said = _ANSWERS.get(str((raw.get("status") or {}).get("response") or ""), CalendarAnswer.NONE)
    if organizer and address.casefold() == organizer.casefold():
        said = CalendarAnswer.ACCEPTED
    return CalendarAttendeeSpec(
        name=str(named.get("name") or ""), address=address, answer=mine if is_me and mine is not None else said, me=is_me
    )


def _zone(name: str) -> str:
    """The IANA zone of Microsoft's name for one (``Israel Standard Time``); empty for a zone of the event's own."""
    if name in win_tz:
        return win_tz[name]
    try:
        return ZoneInfo(name).key if name else ""
    except (KeyError, ValueError):  # no such zone; or no zone's name at all (``tzone://Microsoft/Custom``)
        return ""


__all__ = ["OutlookCalendarSource"]
