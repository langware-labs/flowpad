"""The ``google_calendar`` source's case in the data source matrix, and the ``Double`` it is built on: a Google
Calendar API over a loopback socket, seeded with meetings around now."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.sources.testing.calendar import AccountCalendarDouble

from .test_google_calendar_source import DANA, ME, TOKEN, FakeCalendar, event, person, seed
from .test_google_calendar_source import all_day as all_day_event

_TOLD = {"accepted": "accepted", "tentative": "maybe", "declined": "declined"}


def _invited(id: str, title: str, start: datetime, **more) -> dict:
    """Dana's meeting, the owner invited."""
    people = [person(DANA, "accepted", "Dana Levi"), person(ME)]
    return event(id, title, start, organizer={"email": DANA, "displayName": "Dana Levi"}, attendees=people, **more)


class Double(AccountCalendarDouble):
    """google_calendar as a test double (``EventDouble``); ``count`` events are on it."""

    provider = "google_calendar"
    organizer = DANA

    def __init__(self, count: int = 0):
        super().__init__(FakeCalendar(seed(count)), TOKEN)

    def add(self, title: str, start: datetime, *, all_day: bool = False) -> dict:
        id = self.new_id()
        return self.keep(all_day_event(id, title, start.date()) if all_day else event(id, title, start))

    def invite(self, title: str, start: datetime) -> dict:
        return self.keep(_invited(self.new_id(), title, start))

    def change(self, external_id: str, *, title: str = "", start: datetime | None = None) -> dict:
        held = self.held(external_id)
        held["summary"] = title or held["summary"]
        if start is not None:
            held["start"]["dateTime"], held["end"]["dateTime"] = start.isoformat(), (start + timedelta(hours=1)).isoformat()
        return {"external_id": external_id}

    def call_off(self, external_id: str) -> dict:
        self.held(external_id)["status"] = "cancelled"
        return {"external_id": external_id}

    def remove(self, external_id: str) -> dict:
        """The owner deletes it: Google goes on listing it as cancelled, an invitation as declined too."""
        held = self.held(external_id)
        held["status"] = "cancelled"
        for me in (p for p in held.get("attendees") or [] if p.get("self")):
            me["responseStatus"] = "declined"
        return {"external_id": external_id}

    def repeat(self, title: str, start: datetime, times: int, *, invited: bool = False) -> dict:
        id = self.new_id()
        make = _invited if invited else event
        made = [make(f"{id}_{n}", title, start + timedelta(days=n), recurringEventId=id) for n in range(times)]
        return {"external_id": id, "occurrences": [self.keep(e)["external_id"] for e in made]}

    def told(self, external_id: str) -> str:
        return _TOLD.get(self.api.answers.get(external_id, ""), "")


@contextmanager
def case(monkeypatch, tmp_path):
    with Double(4) as double:
        monkeypatch.setattr(DataDriver.loaded("google_calendar"), "credentials_for", double.credentials)
        yield {"config": double.config, "min_items": 4, "double": double}
