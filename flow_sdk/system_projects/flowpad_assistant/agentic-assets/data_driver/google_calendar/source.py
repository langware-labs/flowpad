"""``GoogleCalendarSource`` — the events of one Google calendar, read through the Calendar API v3.

**It reads, and answers.** The one thing it writes is the owner's own answer to an invitation
(``answer_entry``); the class has no create, update or delete for the application to find.

**A pass lists the window whole** (``CalendarSource.window``): repeating events expanded into their
occurrences, every page read before the first item is handed over. So a listing is one consistent picture,
and a failure on any page raises instead of looking like a shorter calendar — what a pass does not list
leaves the application.

**The identity is the event id within its calendar.** Google gives the same meeting the same id in every
calendar it is on, so the calendar is part of the origin; a moved occurrence keeps its id.
"""
from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Optional, Union
from urllib.parse import quote

import httpx

from flow_sdk.api.api_types.api_field import Sharing
from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef
from flow_sdk.sources import http
from flow_sdk.sources.base import CollectionSource
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.config import ChoiceEntry, SourceConfig, choice_id, config_field
from flow_sdk.sources.errors import AccessDenied, NotFound, Rejected, SourceError, is_transient
from flow_sdk.sources.families import CalendarSource
from flow_sdk.sources.protocols import EntryAnswering, Verdict
from flow_sdk.sources.values.items import (
    CalendarAnswer,
    CalendarAttendeeSpec,
    CalendarEntryData,
    CalendarStatus,
    SourceItemSpec,
)
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.query import DataQuery
from flow_sdk.utils.serialization import iso_to_utc

CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"
#: Google's own name for the account's main calendar.
PRIMARY = "primary"
#: The API's ceiling on one page of events, and of calendars.
PAGE_LIMIT = 2500
CALENDARS_LIMIT = 250
#: Only what is read, so nothing can come to depend on a field never asked for.
EVENT_FIELDS = (
    "id,iCalUID,status,summary,description,location,htmlLink,hangoutLink,recurringEventId,"
    "start,end,organizer(email,displayName,self),attendees(email,displayName,responseStatus,self,resource),"
    "conferenceData(entryPoints(entryPointType,uri))"
)
_NO_CREDENTIAL = "No Google credential on this machine. Connect Google to read this calendar."
#: The sign-in this driver reads through (its dependencies): a refusal names it, so one Reconnect fixes it.
_SIGN_IN = ConnectionRef(provider="google", group="calendar")
_ANSWERS = {
    "accepted": CalendarAnswer.ACCEPTED,
    "tentative": CalendarAnswer.MAYBE,
    "declined": CalendarAnswer.DECLINED,
}
_RESPONSES = {answer: status for status, answer in _ANSWERS.items()}


class GoogleCalendarConfig(SourceConfig):
    """What a google_calendar source is configured with."""

    #: A calendar's id; empty is the account's main one. Often a person's address, so it stays on this machine.
    calendar: Union[str, ChoiceEntry] = config_field("", sharing=Sharing.PRIVATE)
    base_url: str = ""


class GoogleCalendarSource(CalendarSource, CollectionSource, EntryAnswering):

    Config = GoogleCalendarConfig
    provider = "google_calendar"
    connection = "google"
    identity_config_key = "calendar"

    def __init__(self, binding: SourceBinding) -> None:
        super().__init__(binding)
        self._http: Optional[httpx.AsyncClient] = None
        #: The calendar's own name, as the last listing said it.
        self._calendar_name = ""

    @classmethod
    def connection_probe_url(cls, config):
        """Where the sign-in is checked when this source reads a host of its own."""
        base = str((config or {}).get("base_url") or "").rstrip("/")
        return f"{base}/users/me/calendarList" if base else None

    @property
    def _calendar(self) -> str:
        return choice_id(self.config.get("calendar")) or PRIMARY

    def _is_me(self, person: dict) -> bool:
        """Whether ``person`` (an attendee or organizer) is the account's owner. Google's ``self`` is whoever the
        CALENDAR belongs to, so on any but the account's own it is somebody else."""
        return self._calendar == PRIMARY and bool(person.get("self"))

    def _events(self, key: str = "") -> str:
        """The route of the calendar's events, or of one of them."""
        path = f"/calendars/{quote(self._calendar, safe='')}/events"
        return f"{path}/{quote(key, safe='')}" if key else path

    def origin(self, key: str, *within: str) -> CloudOrigin:
        return super().origin(key, *(within or (self._calendar,)))

    async def _open(self) -> None:
        self._http = http.client()

    async def _close(self) -> None:
        if self._http is not None:
            client, self._http = self._http, None
            await client.aclose()

    # ── read ────────────────────────────────────────────────────────────────
    async def _scan(self, query: Optional[DataQuery]) -> list[tuple[str, dict]]:
        since, until = self.window()
        params = {
            "singleEvents": "true",
            # A meeting its organizer called off is still said, as Cancelled (``_shown``).
            "showDeleted": "true",
            "timeMin": since.isoformat(),
            "timeMax": until.isoformat(),
            "maxResults": str(PAGE_LIMIT),
            "fields": f"summary,nextPageToken,items({EVENT_FIELDS})",
        }
        found: dict[str, dict] = {}
        while True:
            page = await self._get(self._events(), params)
            self._calendar_name = str(page.get("summary") or "")
            found.update({str(e["id"]): e for e in page.get("items") or [] if _shown(e)})
            token = page.get("nextPageToken")
            if not token:
                return sorted(found.items())
            params["pageToken"] = str(token)

    async def _lookup(self, key: str) -> Optional[dict]:
        try:
            event = await self._get(self._events(key), {"fields": EVENT_FIELDS})
        except NotFound:
            return None
        return event if _shown(event) else None

    def _item(self, key: str, raw: dict) -> SourceItemSpec:
        start, all_day = _when(raw.get("start"))
        end, _ = _when(raw.get("end"))
        assert start is not None  # ``_shown`` keeps no event without one
        people = [p for p in raw.get("attendees") or [] if isinstance(p, dict) and not p.get("resource")]
        mine = next(filter(self._is_me, people), None)
        organizer = raw.get("organizer") if isinstance(raw.get("organizer"), dict) else None
        link = str(raw.get("htmlLink") or "")
        data = CalendarEntryData(
            title=raw.get("summary") or None,
            text=plain_text(str(raw.get("description") or "")) or None,
            url=link or None,
            uid=str(raw.get("iCalUID") or ""),
            start=start,
            end=max(end or start, start),
            all_day=all_day,
            timezone=str((raw.get("start") or {}).get("timeZone") or ""),
            organizer=_person(organizer, people, me=self._is_me(organizer)) if organizer else None,
            attendees=tuple(_person(p, me=self._is_me(p)) for p in people),
            my_answer=_answer(mine) if mine else None,
            location=str(raw.get("location") or ""),
            join_url=_join_url(raw),
            status=CalendarStatus(raw["status"]) if raw.get("status") in set(CalendarStatus) else CalendarStatus.CONFIRMED,
            # The main calendar's own name is the account's address: said as "main" by whoever draws it.
            calendar="" if self._calendar == PRIMARY else self._calendar_name,
            series=str(raw.get("recurringEventId") or ""),
        )
        return SourceItemSpec(origin=self.origin(key).model_copy(update={"url": link or None}), data=data)

    # ── answer ──────────────────────────────────────────────────────────────
    async def answer_entry(self, target: CloudOrigin, answer: CalendarAnswer) -> SourceItemSpec:
        self._require_writable()
        key = self._key_of(target)
        event = await self._get(self._events(key), {})
        mine = next(filter(self._is_me, event.get("attendees") or []), None)
        if mine is None or event.get("status") == "cancelled":
            raise Rejected("You are not invited to this meeting, so there is nothing to answer.")
        mine["responseStatus"] = _RESPONSES[answer]
        # ``attendeesOmitted``: only this person's row is sent, so nobody else's answer can be overwritten.
        # Google tells an organizer on Google Calendar by itself; ``externalOnly`` mails one who is not.
        only_mine = {"attendeesOmitted": True, "attendees": [mine]}
        await self._call("PATCH", self._events(key), {"sendUpdates": "externalOnly", "fields": "id"}, only_mine)
        return self._item(key, event)

    # ── setup ───────────────────────────────────────────────────────────────
    async def verify(self) -> Verdict:
        """Can this machine's Google sign-in read the chosen calendar?"""
        if self.credentials.token is None:
            return Verdict(ready=False, detail=_NO_CREDENTIAL)
        try:
            async with self:
                # The events, not the calendar: one shared as busy / free only lists those.
                await self._get(self._events(), {"maxResults": "1", "fields": "summary"})
        except NotFound:
            return Verdict(ready=False, detail="This Google account has no such calendar. Pick another one, then verify the source.")
        except SourceError as exc:
            if is_transient(exc):
                raise  # Google did not answer: that says nothing about the setup
            return Verdict(ready=False, detail=f"Google refused the sign-in ({exc}). Connect Google Calendar again.")
        return Verdict(ready=True)

    async def choices(self, field: str) -> list[dict]:
        """The account's other calendars, by name. The main one is the empty field, so it is not listed."""
        if field != "calendar":
            return []
        if self.credentials.token is None:
            raise AccessDenied(_NO_CREDENTIAL)
        out: list[dict] = []
        params = {"maxResults": str(CALENDARS_LIMIT), "fields": "nextPageToken,items(id,summary,summaryOverride,primary)"}
        while True:
            page = await self._get("/users/me/calendarList", params)
            out += [
                {"id": str(c["id"]), "name": str(c.get("summaryOverride") or c.get("summary") or c["id"])}
                for c in page.get("items") or []
                if c.get("id") and not c.get("primary")
            ]
            token = page.get("nextPageToken")
            if not token:
                return out
            params["pageToken"] = str(token)

    # ── transport ───────────────────────────────────────────────────────────
    async def _get(self, path: str, params: dict[str, str]) -> dict:
        return await self._call("GET", path, params)

    async def _call(self, method: str, path: str, params: dict[str, str], payload: Optional[dict] = None) -> dict:
        self._require_open()
        assert self._http is not None
        if self.credentials.token is None:
            raise AccessDenied(_NO_CREDENTIAL)
        base = str(self.config.get("base_url") or CALENDAR_API_BASE).rstrip("/")
        response = await http.request(
            self._http,
            method,
            f"{base}{path}",
            params=params,
            json=payload,
            headers={"Authorization": f"Bearer {self.credentials.token.get_secret_value()}"},
            ok_statuses=tuple(range(400, 600)),  # read below, with the words Google nests in its error
        )
        try:
            body: Any = response.json()
        except ValueError:
            body = None
        if response.status_code >= 400:
            error = body.get("error") if isinstance(body, dict) else None
            reason = str(error.get("message") or "")[:200] if isinstance(error, dict) else ""
            status = 404 if response.status_code == 410 else response.status_code  # Gone: deleted at Google
            raise http.error_for_status(
                status, "check the sign-in and the calendar", reason=reason, headers=response.headers, connection=_SIGN_IN
            )
        if not isinstance(body, dict):
            raise Rejected("Google Calendar body with something other than an object")
        return body


# ── helpers ──────────────────────────────────────────────────────────────────


def _shown(event: Any) -> bool:
    """Whether an event belongs on the calendar. A cancelled one only when somebody else called it off; one
    deleted from the owner's own calendar is gone. Google strips an own deleted event to little more than its id,
    and says a meeting the owner was invited to and removed as cancelled with the owner's answer "declined"."""
    if not isinstance(event, dict) or not event.get("id") or _when(event.get("start"))[0] is None:
        return False
    if event.get("status") != "cancelled":
        return True
    organizer = event.get("organizer") or {}
    removed = any(p.get("self") and p.get("responseStatus") == "declined" for p in event.get("attendees") or [])
    return bool(event.get("summary") and organizer and not organizer.get("self") and not removed)


def _when(value: Any) -> tuple[Optional[datetime], bool]:
    """``(moment, all day)`` of an event's start or end: a ``dateTime``, or a ``date`` at UTC midnight."""
    if not isinstance(value, dict):
        return None, False
    if value.get("dateTime"):
        return iso_to_utc(value["dateTime"]), False
    return iso_to_utc(value.get("date")), bool(value.get("date"))


def _answer(person: dict) -> CalendarAnswer:
    return _ANSWERS.get(str(person.get("responseStatus") or ""), CalendarAnswer.NONE)


def _person(raw: dict, people: Any = (), *, me: bool = False) -> CalendarAttendeeSpec:
    """One person; the organizer's answer is on their row among ``people``, when they have one."""
    address = str(raw.get("email") or "")
    listed = next((p for p in people if address and p.get("email") == address), raw)
    return CalendarAttendeeSpec(
        name=str(raw.get("displayName") or listed.get("displayName") or ""),
        address=address,
        answer=_answer(listed),
        me=me,
    )


def _join_url(raw: dict) -> str:
    points = (raw.get("conferenceData") or {}).get("entryPoints") or []
    video = next((p.get("uri") for p in points if p.get("entryPointType") == "video"), "")
    return str(raw.get("hangoutLink") or video or "")


_BLOCKS = frozenset({"br", "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "tr"})


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _BLOCKS and tag != "br":
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(description: str) -> str:
    """A description as text: Google keeps what a person formatted as HTML, and the rest as typed."""
    if not re.search(r"</?[a-zA-Z][^>]*>", description):
        return description.strip()
    reader = _Text()
    reader.feed(description)
    reader.close()
    return re.sub(r"\n{3,}", "\n\n", "".join(reader.parts)).strip()


__all__ = ["GoogleCalendarSource", "plain_text"]
