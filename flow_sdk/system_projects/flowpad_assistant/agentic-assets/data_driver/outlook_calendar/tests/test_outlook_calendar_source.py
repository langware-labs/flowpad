"""The ``outlook_calendar`` source against a loopback Microsoft Graph: what is Microsoft's own. What every calendar
does (repeating and all-day events, changes, answers, a failed read) is ``flow_sdk.ingest.event_suite``'s.

Real sockets and real query strings: the fake answers as Graph does, down to refusing what it refuses.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import pytest
from pydantic import SecretStr

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.ingest.health import SourceHealth, classify
from flow_sdk.ingest.testing import local_http_server
from flow_sdk.sources import CloudOrigin
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.errors import AccessDenied, Rejected
from flow_sdk.sources.testing import Subject, checks_for
from flow_sdk.sources.values.items import CalendarAnswer

module = asset_module("outlook_calendar")
OutlookCalendarSource = module.OutlookCalendarSource

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

TOKEN = "eyJ.calendar-double"
ME, DANA, AMIT = "noa@acme.test", "dana@acme.test", "amit@acme.test"
TEAM = "AAMk-team="
_JSON = {"Content-Type": "application/json"}


def said(moment: datetime) -> dict:
    """A moment as Graph writes one: seven digits after the second, and the zone beside it."""
    return {"dateTime": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": "UTC"}


def named(address: str, name: str = "") -> dict:
    return {"emailAddress": {"address": address, "name": name}}


def person(address: str, answer: str = "none", name: str = "", kind: str = "required") -> dict:
    return {**named(address, name), "type": kind, "status": {"response": answer, "time": "0001-01-01T00:00:00Z"}}


def event(id: str, subject: str | None, start: datetime, minutes: int = 60, **more) -> dict:
    """The owner's own timed event, as Graph sends one."""
    return {
        "id": id, "uid": f"{id}@acme.test", "iCalUId": f"040000{id}", "subject": subject, "body": {"contentType": "text", "content": ""},
        "location": {"displayName": ""}, "webLink": f"https://outlook.test/?itemid={id}", "onlineMeeting": None,
        "onlineMeetingUrl": None, "start": said(start), "end": said(start + timedelta(minutes=minutes)),
        "originalStartTimeZone": "Israel Standard Time", "isAllDay": False, "isCancelled": False, "isOrganizer": True,
        "responseStatus": {"response": "organizer"}, "organizer": named(ME, "Noa Bar"), "attendees": [],
        "seriesMasterId": None, **more,
    }


def invited(id: str, subject: str, start: datetime, **more) -> dict:
    """Dana's meeting, the owner invited: their answer is on the event, and no row carries anybody's."""
    return event(id, subject, start, **{
        "isOrganizer": False, "responseStatus": {"response": "notResponded"}, "organizer": named(DANA, "Dana Levi"),
        "attendees": [person(ME, name="Noa Bar"), person(AMIT)], **more,
    })


def seed(count: int = 4) -> list[dict]:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    return [event(f"ev{n}", f"Meeting {n}", now + timedelta(hours=n)) for n in range(1, count + 1)]


class FakeGraph:
    """The calendar half of Graph. ``calendars`` maps an id to its name, owner and events ("" is the main one);
    ``fail`` is the answer every request gets while set; ``page`` the most events one page carries."""

    def __init__(self, events: list[dict] | None = None):
        self.calendars = {"": {"name": "Calendar", "owner": ME, "events": events if events is not None else seed()}}
        self.page = 1000
        self.fail: tuple[int, str, str] | None = None
        #: ``(status, first event)``: the one listing that fails, and from where (an outage in the middle of a pass).
        self.break_at: tuple[int, int] | None = None
        self.requests: list[tuple[str, str, dict]] = []
        #: The owner's answer as Graph passed it on, by event: the action, and whether the organizer is told.
        self.answers: dict[str, tuple[str, dict]] = {}
        self.url = ""

    @property
    def events(self) -> list[dict]:
        return self.calendars[""]["events"]

    @events.setter
    def events(self, value: list[dict]) -> None:
        self.calendars[""]["events"] = value

    def __call__(self, path, headers):
        url, method = urlsplit(path), headers.get("_method", "GET")
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.requests.append((method, url.path, params))
        skip = int(params.get("$skip") or 0)
        listing = url.path.endswith("/calendarView")
        if self.fail:
            return self._error(*self.fail)
        if self.break_at and listing and skip >= self.break_at[1]:
            (status, _), self.break_at = self.break_at, None
            return self._error(status, "", "down")
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._error(401, "InvalidAuthenticationToken", "Access token is empty.")
        if 'IdType="ImmutableId"' not in headers.get("Prefer", ""):
            return self._error(400, "ErrorTest", "this request would name events differently")
        parts = [unquote(p) for p in url.path.strip("/").split("/")][1:]
        if parts == ["calendars"]:
            rows = [{"id": i or "AAMk-main=", "name": c["name"], "isDefaultCalendar": not i} for i, c in self.calendars.items()]
            return self._ok({"value": rows})
        chosen = ""
        if parts[0] == "calendars":
            chosen, parts = parts[1], parts[2:]
        calendar = self.calendars.get(chosen)
        if calendar is None:
            return self._error(400, "ErrorInvalidIdMalformed", "Id is malformed.")
        if parts in ([], ["calendar"]):
            return self._ok({"name": calendar["name"], "owner": {"name": "", "address": calendar["owner"]}})
        if parts == ["events"]:
            return self._ok({"value": [{"id": e["id"]} for e in calendar["events"][: int(params["$top"])]]})
        if listing:
            return self._view(calendar, params, skip, url.path)
        hit = next((e for e in calendar["events"] if e["id"] == parts[1]), None)
        # A series is an event too: every occurrence reads what is answered on it.
        hits = [hit] if hit else [e for e in calendar["events"] if e.get("seriesMasterId") == parts[1]]
        if method == "POST" and hits:
            return self._answer(parts[1], hits, parts[2], json.loads(headers["_body"]))
        if hit is None:
            return self._error(404, "ErrorItemNotFound", "The specified object was not found in the store.")
        return self._ok(hit)

    def _answer(self, id: str, hits: list[dict], action: str, body: dict):
        """As Exchange does: 202 with no body, and a declined meeting leaves the calendar."""
        self.answers[id] = (action, body)
        for hit in hits:
            if action == "decline":
                self.events.remove(hit)
            else:
                hit["responseStatus"] = {"response": {"accept": "accepted", "tentativelyAccept": "tentativelyAccepted"}[action]}
        return 202, b"", {}

    def _view(self, calendar: dict, params: dict, skip: int, path: str):
        def at(value: dict) -> datetime:
            return datetime.fromisoformat(value["dateTime"][:19] + "+00:00")

        since, until = (datetime.fromisoformat(params[k]) for k in ("startDateTime", "endDateTime"))
        rows = [e for e in calendar["events"] if at(e["end"]) > since and at(e["start"]) < until]
        if "$select" in params:  # Graph leaves this one out, even asked for by name
            rows = [{k: v for k, v in e.items() if k != "uid"} for e in rows]
        size = min(int(params["$top"]), self.page)
        body: dict = {"value": rows[skip : skip + size]}
        if skip + size < len(rows):
            body["@odata.nextLink"] = f"{self.url}{path}?{urlencode({**params, '$skip': skip + size})}"
        return self._ok(body)

    @staticmethod
    def _ok(body: dict):
        return 200, json.dumps(body).encode(), _JSON

    @staticmethod
    def _error(status: int, code: str, message: str):
        return status, json.dumps({"error": {"code": code, "message": message}}).encode(), _JSON


def secrets(token: str = TOKEN) -> ResolvedSecrets:
    return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr(token))


@pytest.fixture
def graph():
    fake = FakeGraph()
    with local_http_server(fake) as fake.url:
        yield fake


def _source(graph, calendar="", *, credentials: ResolvedSecrets | None = None, read_only: bool = False):
    config = {"base_url": graph.url, **({"calendar": calendar} if calendar else {})}
    return OutlookCalendarSource(SourceBinding(config=config, credentials=credentials or secrets(), read_only=read_only))


async def _entries(graph, calendar="") -> dict:
    async with _source(graph, calendar) as source:
        return {item.origin.key: item.data async for item in source.iterate()}


@pytest.mark.parametrize("check", checks_for(OutlookCalendarSource), ids=str)
async def test_conformance(check, graph):
    await check.run(Subject(
        source=lambda: _source(graph),
        seeded=tuple(CloudOrigin(kind="outlook_calendar", namespace="main", key=e["id"]) for e in graph.events),
    ))


async def test_an_event_becomes_an_entry_with_everything_the_page_shows(graph):
    start = datetime.now(timezone.utc).replace(microsecond=0)
    graph.events = [invited(
        "rev", "Design review", start, location={"displayName": "Room 4"}, onlineMeeting={"joinUrl": "https://teams.test/abc"},
        body={"contentType": "text", "content": "Walk the screens.\r\n"}, seriesMasterId="rev-series",
        responseStatus={"response": "tentativelyAccepted"},
        attendees=[person(DANA, name="Dana Levi"), person(ME.upper(), name="Noa Bar"), person(AMIT), person("room4@acme.test", "accepted", kind="resource")],
    )]
    entry = (await _entries(graph))["rev"]
    assert (entry.title, entry.location, entry.join_url) == ("Design review", "Room 4", "https://teams.test/abc")
    assert (entry.text, entry.url) == ("Walk the screens.", "https://outlook.test/?itemid=rev")
    assert (entry.start, entry.end, entry.item_time) == (start, start + timedelta(hours=1), start)
    assert (entry.timezone, entry.all_day, entry.series, entry.uid) == ("Asia/Jerusalem", False, "rev-series", "rev@acme.test")
    assert (entry.organizer.name, entry.organizer.address, entry.organizer.me) == ("Dana Levi", DANA, False)
    assert [(p.name or p.address, p.answer.value, p.me) for p in entry.attendees] == [
        ("Dana Levi", "accepted", False), ("Noa Bar", "maybe", True), (AMIT, "none", False)
    ], "people only: a room is not an attendee; the owner's answer is the event's, and the organizer comes"
    assert entry.my_answer is CalendarAnswer.MAYBE and entry.calendar == ""


@pytest.mark.parametrize("name, zone", [
    ("GTB Standard Time", "Europe/Bucharest"), ("Europe/Paris", "Europe/Paris"), ("tzone://Microsoft/Custom", ""), ("", ""),
])
async def test_a_time_zone_is_said_by_its_standard_name(graph, name, zone):
    graph.events = [event("ev1", "Meeting", datetime.now(timezone.utc), originalStartTimeZone=name)]
    assert (await _entries(graph))["ev1"].timezone == zone


async def test_the_window_is_the_past_30_days_and_the_next_90(graph):
    await _entries(graph)
    asked = next(params for _, path, params in graph.requests if path.endswith("/calendarView"))
    since, until = (datetime.fromisoformat(asked[k]) for k in ("startDateTime", "endDateTime"))
    assert until - since == timedelta(days=120)


async def test_another_calendar_is_picked_by_name_and_read_by_its_id(graph):
    """Its events are somebody else's to answer: nobody on it is the account's owner."""
    graph.calendars[TEAM] = {"name": "Team", "owner": DANA, "events": [invited("ev1", "Team sync", datetime.now(timezone.utc))]}
    async with _source(graph) as source:
        assert await source.choices("calendar") == [{"id": TEAM, "name": "Team"}] and await source.choices("base_url") == []
    entry = (await _entries(graph, {"id": TEAM, "name": "Team"}))["ev1"]
    assert (entry.title, entry.calendar, entry.my_answer) == ("Team sync", "Team", None) and not any(p.me for p in entry.attendees)
    main, team = _source(graph), _source(graph, TEAM)
    assert main.origin("ev1") != team.origin("ev1"), "the same meeting in two calendars is two entries"
    async with team:
        with pytest.raises(Rejected):
            await team.answer_entry(team.origin("ev1"), CalendarAnswer.ACCEPTED)
    assert not graph.answers


@pytest.mark.parametrize("answer, health", [
    ((401, "InvalidAuthenticationToken", "Lifetime validation failed, the token is expired."), SourceHealth.CONFIG_ERROR),
    ((403, "ErrorAccessDenied", "Access is denied. Check credentials and try again."), SourceHealth.CONFIG_ERROR),
])
async def test_a_refused_sign_in_needs_the_person(graph, answer, health):
    graph.fail = answer
    with pytest.raises(Exception) as caught:
        await _entries(graph)
    assert classify(caught.value)[0] is health
    verdict = await _source(graph).verify()
    assert not verdict.ready and answer[2] in verdict.detail


@pytest.mark.parametrize("answer", [(429, "ApplicationThrottled", "slow down"), (503, "serviceNotAvailable", "down")])
async def test_an_outage_is_the_next_passes_to_retry_and_says_nothing_about_the_setup(graph, answer):
    graph.fail = answer
    with pytest.raises(Exception) as caught:
        await _entries(graph)
    assert classify(caught.value)[0] is not SourceHealth.CONFIG_ERROR
    with pytest.raises(Exception):
        await _source(graph).verify()


async def test_verify_says_what_is_missing(graph):
    assert (await _source(graph).verify()).ready
    gone = await _source(graph, "not-an-id").verify()
    assert not gone.ready and "no such calendar" in gone.detail
    nobody = await _source(graph, credentials=ResolvedSecrets(shape=AuthShape.CONNECTOR)).verify()
    assert not nobody.ready and "Connect Microsoft" in nobody.detail


async def test_a_read_only_source_answers_nothing(graph):
    async with _source(graph, read_only=True) as source:
        with pytest.raises(AccessDenied):
            await source.answer_entry(source.origin("ev1"), CalendarAnswer.ACCEPTED)
    assert not graph.requests


async def test_the_driver_is_a_calendar_that_asks_to_write_only_to_answer():
    driver = await DataDriver.get("outlook_calendar")
    assert (driver.family, driver.sends, driver.supports_projects, driver.is_system_of_record) == ("calendar", False, False, False)
    need = driver.manifest.dependencies["connection.microsoft"].connection
    assert (need.scopes, need.write_scopes) == (["Calendars.Read"], ["Calendars.ReadWrite"])
