"""The ``google_calendar`` source against a loopback Calendar API: the contract, the window, repeating, all-day,
hidden and cancelled events, what each failure needs, and that no failure ever reads as an emptier calendar.

Real sockets and real query strings: the fake answers only what the request asked for, as Google does.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from pydantic import SecretStr

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.ingest.health import SourceHealth, classify
from flow_sdk.ingest.testing import local_http_server, make_data_source, position
from flow_sdk.sources import CloudOrigin
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.errors import AccessDenied, Rejected
from flow_sdk.sources.protocols import ByteStore, Mutable
from flow_sdk.sources.testing import Subject, checks_for
from flow_sdk.sources.values.items import CalendarAnswer, CalendarStatus

module = asset_module("google_calendar")
GoogleCalendarSource = module.GoogleCalendarSource

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

TOKEN = "ya29.calendar-double"
ME, DANA, AMIT = "noa@acme.test", "dana@acme.test", "amit@acme.test"
TEAM = "team@group.calendar.test"
_JSON = {"Content-Type": "application/json"}


def person(email: str, answer: str = "needsAction", name: str = "") -> dict:
    out = {"email": email, "responseStatus": answer}
    if name:
        out["displayName"] = name
    if email == ME:
        out["self"] = True
    return out


def event(id: str, summary: str | None, start: datetime, minutes: int = 60, **more) -> dict:
    """A timed event as the API sends one."""
    return {
        "id": id,
        "iCalUID": f"{more.get('recurringEventId') or id}@google.test",
        "status": "confirmed",
        **({"summary": summary} if summary is not None else {}),
        "htmlLink": f"https://calendar.test/event?eid={id}",
        "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Jerusalem"},
        "end": {"dateTime": (start + timedelta(minutes=minutes)).isoformat(), "timeZone": "Asia/Jerusalem"},
        "organizer": {"email": ME, "self": True},
        **more,
    }


def all_day(id: str, summary: str, first: date, days: int = 1, **more) -> dict:
    out = event(id, summary, datetime(2000, 1, 1, tzinfo=timezone.utc), **more)
    return {**out, "start": {"date": first.isoformat()}, "end": {"date": (first + timedelta(days=days)).isoformat()}}


def seed(count: int = 4, *, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    return [event(f"ev{n}", f"Meeting {n}", now + timedelta(hours=n)) for n in range(1, count + 1)]


class FakeCalendar:
    """The three routes the source reads, and the PATCH of one's own answer. ``calendars`` maps an id to its name and events; ``fail`` is the answer
    every request gets while set; ``page`` the most events one page carries."""

    def __init__(self, events: list[dict] | None = None):
        self.calendars = {ME: {"name": ME, "events": events if events is not None else seed()}}
        self.token = TOKEN
        self.page = 2500
        self.fail: tuple[int, str] | None = None
        #: Fail only from this page of a listing on (an outage in the middle of a pass).
        self.fail_from_page = 0
        self.requests: list[tuple[str, str, dict]] = []
        self.patches: list[dict] = []

    @property
    def events(self) -> list[dict]:
        return self.calendars[ME]["events"]

    @events.setter
    def events(self, value: list[dict]) -> None:
        self.calendars[ME]["events"] = value

    def __call__(self, path, headers):
        url = urlsplit(path)
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.requests.append((headers.get("_method", "GET"), url.path, params))
        page = int(params.get("pageToken") or 0)
        if self.fail and page >= self.fail_from_page:
            return self._error(*self.fail)
        if headers.get("Authorization") != f"Bearer {self.token}":
            return self._error(401, "Request had invalid authentication credentials.")
        parts = [unquote(p) for p in url.path.strip("/").split("/")]
        if parts == ["users", "me", "calendarList"]:
            rows = [{"id": i, "summary": c["name"], **({"primary": True} if i == ME else {})} for i, c in self.calendars.items()]
            return self._ok({"items": rows})
        if len(parts) < 3 or parts[0] != "calendars" or parts[2] != "events":
            return self._error(404, "Not Found")
        calendar = self.calendars.get(ME if parts[1] == "primary" else parts[1])
        if calendar is None:
            return self._error(404, "Not Found")
        if len(parts) == 4:
            hit = next((e for e in calendar["events"] if e["id"] == parts[3]), None)
            if hit and headers.get("_method") == "PATCH":
                return self._patch(hit, json.loads(headers["_body"]))
            return self._ok(hit) if hit else self._error(404, "Not Found")
        return self._list(calendar, params, page)

    def _patch(self, hit: dict, body: dict):
        """As Google does: the listed people replace the event's, unless ``attendeesOmitted`` says they are only some."""
        self.patches.append(body)
        sent = {p["email"]: p for p in body["attendees"]}
        kept = hit["attendees"] if body.get("attendeesOmitted") else []
        hit["attendees"] = [sent.pop(p["email"], p) for p in kept] + list(sent.values())
        return self._ok({"id": hit["id"]})

    def _list(self, calendar: dict, params: dict, page: int):
        def at(value: dict) -> datetime:
            return datetime.fromisoformat(value.get("dateTime") or f"{value['date']}T00:00:00+00:00")

        floor = datetime.min.replace(tzinfo=timezone.utc)
        since = datetime.fromisoformat(params["timeMin"]) if "timeMin" in params else floor
        until = datetime.fromisoformat(params["timeMax"]) if "timeMax" in params else floor.replace(year=9999)
        rows = [
            e for e in calendar["events"]
            if (e.get("status") != "cancelled" or params.get("showDeleted") == "true")
            and ("start" not in e or (at(e["end"]) > since and at(e["start"]) < until))
        ]
        size = min(int(params.get("maxResults") or 250), self.page)
        body: dict = {"summary": calendar["name"], "items": rows[page : page + size]}
        if page + size < len(rows):
            body["nextPageToken"] = str(page + size)
        return self._ok(body)

    def listings(self) -> list[dict]:
        return [params for _, path, params in self.requests if path.endswith("/events")]

    @staticmethod
    def _ok(body: dict):
        return 200, json.dumps(body).encode(), _JSON

    @staticmethod
    def _error(status: int, message: str):
        return status, json.dumps({"error": {"code": status, "message": message}}).encode(), _JSON


def secrets(token: str = TOKEN) -> ResolvedSecrets:
    return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr(token))


@pytest.fixture
def google():
    fake = FakeCalendar()
    with local_http_server(fake) as url:
        fake.url = url
        yield fake


def _source(google, calendar: str = "", credentials: ResolvedSecrets | None = None) -> GoogleCalendarSource:
    return GoogleCalendarSource(
        SourceBinding(config={"base_url": google.url, "calendar": calendar}, credentials=credentials or secrets())
    )


async def _entries(google, calendar: str = "") -> dict:
    async with _source(google, calendar) as source:
        return {item.origin.key: item.data async for item in source.iterate()}


@pytest.mark.parametrize("check", checks_for(GoogleCalendarSource), ids=str)
async def test_conformance(check, google):
    await check.run(Subject(
        source=lambda: _source(google),
        seeded=tuple(CloudOrigin(kind="google_calendar", namespace="primary", key=e["id"]) for e in google.events),
    ))


async def test_an_event_becomes_an_entry_with_everything_the_page_shows(google):
    start = datetime(2026, 12, 16, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    google.events = [event(
        "rev", "Design review", start, location="Room 4", hangoutLink="https://meet.test/abc",
        description="Walk the <b>screens</b>.<br>Agree &amp; go.", recurringEventId="rev-series",
        organizer={"email": DANA, "displayName": "Dana Levi"},
        attendees=[person(DANA, "accepted", "Dana Levi"), person(ME, "tentative", "Noa Bar"), person(AMIT),
                   {"email": "room4@resource.test", "resource": True, "responseStatus": "accepted"}],
    )]
    async with _source(google) as source:
        entry = source._item("rev", google.events[0]).data
    assert (entry.title, entry.location, entry.join_url) == ("Design review", "Room 4", "https://meet.test/abc")
    assert entry.text == "Walk the screens.\nAgree & go."
    assert entry.start == start and entry.end == start + timedelta(hours=1) and entry.item_time == start
    assert (entry.timezone, entry.all_day, entry.series) == ("Asia/Jerusalem", False, "rev-series")
    assert (entry.organizer.name, entry.organizer.answer) == ("Dana Levi", CalendarAnswer.ACCEPTED)
    assert [(p.name or p.address, p.answer.value, p.me) for p in entry.attendees] == [
        ("Dana Levi", "accepted", False), ("Noa Bar", "maybe", True), (AMIT, "none", False)
    ], "people only: a room is not an attendee"
    assert entry.my_answer is CalendarAnswer.MAYBE and entry.uid == "rev-series@google.test"
    assert entry.url == "https://calendar.test/event?eid=rev" and entry.calendar == ""


async def test_the_window_is_the_past_30_days_and_the_next_90(google):
    now = datetime.now(timezone.utc)
    google.events = [
        event("gone", "Too old", now - timedelta(days=31)), event("past", "Kept", now - timedelta(days=29)),
        event("next", "Kept too", now + timedelta(days=89)), event("far", "Too far", now + timedelta(days=91)),
    ]
    assert sorted(await _entries(google)) == ["next", "past"]
    asked = google.listings()[-1]
    since, until = (datetime.fromisoformat(asked[k]) for k in ("timeMin", "timeMax"))
    assert until - since == timedelta(days=120) and asked["singleEvents"] == "true"


async def test_all_day_entries_keep_their_dates_whatever_the_zone(google):
    google.events = [all_day("off", "Out of office", date.today() + timedelta(days=1), days=2)]
    entry = (await _entries(google))["off"]
    first = datetime.combine(date.today() + timedelta(days=1), datetime.min.time(), timezone.utc)
    assert entry.all_day and (entry.start, entry.end) == (first, first + timedelta(days=2)), "UTC midnight, end exclusive"


async def test_each_occurrence_is_an_entry_of_its_own_and_a_moved_one_keeps_its_identity(google):
    start = datetime.now(timezone.utc).replace(microsecond=0)
    google.events = [event(f"st_{n}", "Standup", start + timedelta(days=n), 15, recurringEventId="st") for n in range(3)]
    before = await _entries(google)
    google.events[1]["start"]["dateTime"] = (start + timedelta(days=1, hours=2)).isoformat()
    google.events[1]["end"]["dateTime"] = (start + timedelta(days=1, hours=3)).isoformat()
    after = await _entries(google)
    assert sorted(before) == sorted(after) == ["st_0", "st_1", "st_2"]
    assert {e.series for e in after.values()} == {"st"}
    assert after["st_1"].start == before["st_1"].start + timedelta(hours=2)


async def test_a_meeting_somebody_called_off_is_cancelled_and_one_you_deleted_is_gone(google):
    soon = datetime.now(timezone.utc) + timedelta(hours=2)
    google.events = [
        event("theirs", "Lunch", soon, status="cancelled", organizer={"email": DANA}),
        event("mine", "Old plan", soon, status="cancelled"),
        {"id": "stub", "status": "cancelled"},
        # A meeting you were invited to and removed: the organizer still has it.
        event("removed", "Not for me", soon, status="cancelled", organizer={"email": DANA}, attendees=[person(ME, "declined")]),
    ]
    entries = await _entries(google)
    assert list(entries) == ["theirs"] and entries["theirs"].status is CalendarStatus.CANCELLED
    async with _source(google) as source:
        assert await source.get(source.origin("mine")) is None and await source.get(source.origin("stub")) is None


async def test_an_event_shown_only_as_busy_has_no_title(google):
    google.events = [event("x", None, datetime.now(timezone.utc), visibility="private")]
    entry = (await _entries(google))["x"]
    assert entry.title is None and entry.item_title == ""


async def test_every_page_is_read_in_one_window(google):
    google.events, google.page = seed(7), 3
    assert len(await _entries(google)) == 7
    asked = google.listings()
    assert [a.get("pageToken") for a in asked] == [None, "3", "6"]
    assert len({(a["timeMin"], a["timeMax"]) for a in asked}) == 1


async def test_another_calendar_is_read_by_its_id_and_named(google):
    google.calendars[TEAM] = {"name": "Team", "events": [event("ev1", "Team sync", datetime.now(timezone.utc))]}
    assert {k: (e.title, e.calendar) for k, e in (await _entries(google, TEAM)).items()} == {"ev1": ("Team sync", "Team")}
    main, team = _source(google), _source(google, TEAM)
    assert main.origin("ev1") != team.origin("ev1"), "the same meeting in two calendars is two entries"


async def test_a_calendar_picked_in_the_form_is_the_one_its_id_names(google):
    """The form stores a pick as its id and its name; a typed id stays a plain string."""
    google.calendars[TEAM] = {"name": "Team", "events": [event("ev1", "Team sync", datetime.now(timezone.utc))]}
    picked = {"id": TEAM, "name": "Team"}
    assert module.GoogleCalendarConfig.validated({"calendar": picked}).calendar.id == TEAM
    assert [e.title for e in (await _entries(google, picked)).values()] == ["Team sync"]
    assert _source(google, picked).origin("ev1") == _source(google, TEAM).origin("ev1")


async def test_the_picker_lists_the_other_calendars_by_name(google):
    google.calendars[TEAM] = {"name": "Team", "events": []}
    async with _source(google) as source:
        assert await source.choices("calendar") == [{"id": TEAM, "name": "Team"}]
        assert await source.choices("base_url") == []


@pytest.mark.parametrize("answer, health", [
    ((401, "Invalid Credentials"), SourceHealth.CONFIG_ERROR),
    ((403, "Request had insufficient authentication scopes."), SourceHealth.CONFIG_ERROR),
])
async def test_a_refused_sign_in_needs_the_person(google, answer, health):
    google.fail = answer
    with pytest.raises(Exception) as caught:
        await _entries(google)
    assert classify(caught.value)[0] is health
    verdict = await _source(google).verify()
    assert not verdict.ready and answer[1] in verdict.detail


@pytest.mark.parametrize("answer", [(429, "slow down"), (403, "Rate Limit Exceeded"), (500, "Backend Error"), (503, "down")])
async def test_an_outage_is_the_next_passes_to_retry_and_says_nothing_about_the_setup(google, answer):
    google.fail = answer
    with pytest.raises(Exception) as caught:
        await _entries(google)
    assert classify(caught.value)[0] is not SourceHealth.CONFIG_ERROR
    with pytest.raises(Exception):
        await _source(google).verify()


async def test_an_outage_in_the_middle_of_a_pass_never_looks_like_a_shorter_calendar(google, monkeypatch):
    driver = DataDriver.loaded("google_calendar")

    async def creds(_row):
        return secrets()

    monkeypatch.setattr(driver, "credentials_for", creds)
    google.events, google.page = seed(6), 2
    row = make_data_source("google_calendar", name="cal", config={"base_url": google.url})
    whole = await driver.traverse(row, position())
    assert len(whole.items) == 6
    google.fail, google.fail_from_page = (503, "down"), 4
    with pytest.raises(Exception):
        await driver.traverse(row, position(whole))


async def test_verify_says_what_is_missing(google):
    assert (await _source(google).verify()).ready
    gone = await _source(google, "deleted@group.test").verify()
    assert not gone.ready and "no such calendar" in gone.detail
    nobody = await _source(google, credentials=ResolvedSecrets(shape=AuthShape.CONNECTOR)).verify()
    assert not nobody.ready and "Connect Google" in nobody.detail


async def test_reading_writes_nothing(google):
    await _entries(google)
    async with _source(google) as source:
        await source.choices("calendar")
        await source.get(source.origin("ev1"))
        assert not isinstance(source, (Mutable, ByteStore))
    assert {method for method, _, _ in google.requests} == {"GET"}


def _invited(id: str = "ev1", **more) -> dict:
    people = [person(DANA, "accepted"), person(AMIT), {**person(ME), "comment": "maybe late"}]
    return event(id, "Planning", datetime.now(timezone.utc), **{"organizer": {"email": DANA}, "attendees": people, **more})


@pytest.mark.parametrize("answer, sent", [("accepted", "accepted"), ("maybe", "tentative"), ("declined", "declined")])
async def test_an_answer_changes_only_the_owners_own_row(google, answer, sent):
    google.events = [_invited()]
    async with _source(google) as source:
        item = await source.answer_entry(source.origin("ev1"), CalendarAnswer(answer))
    assert item.data.my_answer == answer
    assert google.patches == [{"attendeesOmitted": True, "attendees": [{**person(ME, sent), "comment": "maybe late"}]}]
    assert [params for method, _, params in google.requests if method == "PATCH"][0]["sendUpdates"] == "externalOnly"
    stored = (await _entries(google))["ev1"]
    assert stored == item.data, "what is stored at once is what the next pass reads"
    assert [p.answer for p in stored.attendees] == ["accepted", "none", answer]


@pytest.mark.parametrize("more", [{"attendees": [person(DANA)]}, {"status": "cancelled"}])
async def test_a_meeting_with_nothing_to_answer_is_refused_before_any_write(google, more):
    google.events = [_invited(**more)]
    async with _source(google) as source:
        with pytest.raises(Rejected):
            await source.answer_entry(source.origin("ev1"), CalendarAnswer.ACCEPTED)
    assert not google.patches


async def test_on_somebody_elses_calendar_nobody_is_me_and_nothing_is_answered(google):
    """Google marks the calendar's own person ``self``, whoever reads it."""
    google.calendars[TEAM] = {"name": "Team", "events": [_invited()]}
    entry = (await _entries(google, TEAM))["ev1"]
    assert entry.my_answer is None and not any(p.me for p in entry.attendees)
    async with _source(google, TEAM) as source:
        with pytest.raises(Rejected):
            await source.answer_entry(source.origin("ev1"), CalendarAnswer.ACCEPTED)
    assert not google.patches


async def test_a_read_only_source_answers_nothing(google):
    google.events = [_invited()]
    source = GoogleCalendarSource(SourceBinding(config={"base_url": google.url}, credentials=secrets(), read_only=True))
    async with source:
        with pytest.raises(AccessDenied):
            await source.answer_entry(source.origin("ev1"), CalendarAnswer.ACCEPTED)
    assert not google.requests


async def test_the_driver_is_a_calendar_kept_out_of_projects():
    driver = await DataDriver.get("google_calendar")
    assert (driver.family, driver.sends, driver.supports_projects, driver.is_system_of_record) == ("calendar", False, False, False)
    assert (driver.manifest.auth.connector, driver.manifest.auth.group) == ("google", "calendar")
