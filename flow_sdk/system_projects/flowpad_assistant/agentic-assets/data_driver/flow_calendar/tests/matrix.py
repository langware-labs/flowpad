"""The ``flow_calendar`` source's case in the data source matrix, and its ``Double``: one person's own Flowpad events.

There is no outside system to double — the entries are the record. What somebody else does arrives as a
conversation message, so the double writes that message and hands it to the application's own door (``take``).
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.schema.data_spec.event_invite_spec import EventInvite
from flow_sdk.tasks.identity import LOCAL_USER

from .test_flow_calendar_source import MAYA, NOA, _arrives

PRINCIPAL = f"user:{mint_uuid()}"


class Double:
    """flow_calendar as a test double (``EventDouble``), on the local person's own calendar: they are signed in as
    ``NOA`` while it is open."""

    provider = "flow_calendar"
    organizer = MAYA.address

    def __init__(self):
        self.config = {"principal": LOCAL_USER}
        self.fields: dict = {}
        self._invites: dict[str, EventInvite] = {}
        self._signed_in = patch("flow_sdk.tasks.identity.local_email", lambda: NOA.address)

    def __enter__(self) -> "Double":
        self._signed_in.start()
        return self

    def __exit__(self, *exc) -> None:
        self._signed_in.stop()

    async def credentials(self, _row):
        from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets  # noqa: PLC0415

        return ResolvedSecrets(shape=AuthShape.NONE)

    def add(self, title: str, start: datetime, *, all_day: bool = False) -> dict:
        id, lasts = f"{mint_uuid()}@flowpad", timedelta(days=1) if all_day else timedelta(hours=1)
        made = {"uid": id, "title": title, "start": start.isoformat(), "end": (start + lasts).isoformat(), "all_day": all_day}
        return {"external_id": id, "made": made}

    def invite(self, title: str, start: datetime) -> dict:
        return self._said(EventInvite(event_id=f"{mint_uuid()}@flowpad", title=title, start=start,
                                      end=start + timedelta(hours=1), organizer=MAYA, attendees=[NOA]))

    def change(self, external_id: str, *, title: str = "", start: datetime | None = None) -> dict:
        held = self._invites[external_id]
        start = start or held.start
        return self._said(held.model_copy(update={"title": title or held.title, "start": start, "end": start + timedelta(hours=1)}))

    def _said(self, invite: EventInvite) -> dict:
        self._invites[invite.event_id] = invite
        return {"external_id": invite.event_id, "invite": invite}

    async def take(self, source, delivered: dict) -> None:
        from flow_sdk.stream_inbox import event_invites  # noqa: PLC0415

        if made := delivered.get("made"):
            await source.create_item(made)
        elif invite := delivered.get("invite"):
            if "message" not in delivered:  # the same delivery again is the same message
                delivered["message"] = await _arrives(invite)
            await event_invites.take(delivered["message"])


@contextmanager
def case(monkeypatch, tmp_path):
    async def prepare(source_id: str) -> dict:
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

        start = datetime.now(timezone.utc) + timedelta(days=1)
        source = await DataSource.get_one({"id": source_id})
        await source.create_item({"title": "Matrix event", "start": start.isoformat(),
                                  "end": (start + timedelta(minutes=30)).isoformat()})
        return {}

    yield {"config": {"principal": PRINCIPAL}, "min_items": 1, "prepare": prepare}
