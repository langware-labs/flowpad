"""The ``outlook_calendar`` source's case in the data source matrix, and the ``Double`` it is built on: a Microsoft
Graph calendar over a loopback socket, seeded with meetings around now."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.sources.testing.calendar import AccountCalendarDouble

from .test_outlook_calendar_source import DANA, TOKEN, FakeGraph, event, said, seed
from .test_outlook_calendar_source import invited as invited_event

_TOLD = {"accept": "accepted", "tentativelyAccept": "maybe", "decline": "declined"}


class Double(AccountCalendarDouble):
    """outlook_calendar as a test double (``EventDouble``); ``count`` events are on it."""

    provider = "outlook_calendar"
    organizer = DANA

    def __init__(self, count: int = 0):
        super().__init__(FakeGraph(seed(count)), TOKEN)

    def add(self, title: str, start: datetime, *, all_day: bool = False) -> dict:
        return self.keep(event(self.new_id(), title, start, 24 * 60 if all_day else 60, isAllDay=all_day))

    def invite(self, title: str, start: datetime) -> dict:
        return self.keep(invited_event(self.new_id(), title, start))

    def change(self, external_id: str, *, title: str = "", start: datetime | None = None) -> dict:
        held = self.held(external_id)
        held["subject"] = title or held["subject"]
        if start is not None:
            held["start"], held["end"] = said(start), said(start + timedelta(hours=1))
        return {"external_id": external_id}

    def call_off(self, external_id: str) -> dict:
        held = self.held(external_id)
        held["isCancelled"], held["subject"] = True, f"Canceled: {held['subject']}"
        return {"external_id": external_id}

    def remove(self, external_id: str) -> dict:
        self.api.events.remove(self.held(external_id))
        return {"external_id": external_id}

    def repeat(self, title: str, start: datetime, times: int, *, invited: bool = False) -> dict:
        id = self.new_id()
        make = invited_event if invited else event
        made = [make(f"{id}_{n}", title, start + timedelta(days=n), seriesMasterId=id) for n in range(times)]
        return {"external_id": id, "occurrences": [self.keep(e)["external_id"] for e in made]}

    def told(self, external_id: str) -> str:
        action, body = self.api.answers.get(external_id, ("", {}))
        return _TOLD[action] if body.get("sendResponse") else ""


@contextmanager
def case(monkeypatch, tmp_path):
    with Double(4) as double:
        monkeypatch.setattr(DataDriver.loaded("outlook_calendar"), "credentials_for", double.credentials)
        yield {"config": double.config, "min_items": 4, "double": double}
