"""``AccountCalendar`` — one calendar of an account somebody signs in to (Google, Microsoft), whatever service keeps it.

A driver subclasses it and owns its service's half: the listing (``_scan``), one event (``_event``), how an event
reads as an entry (``_item``), how an answer is given (``_give``), and the account's other calendars
(``_calendars``). What is the same for every such calendar is here:

* **Which calendar.** ``calendar`` in the config, picked by name; empty is the account's main one. The calendar is
  part of an entry's identity, because a meeting carries the same id in every calendar it is on.
* **Answering.** Only on the main calendar: on any other one, the answer would be somebody else's. An event nobody
  invited the owner to, or one called off, is refused before anything is written. An answer for a whole series is
  given on the series, which every occurrence names (``series``).
* **Failing.** A refused sign-in names the connection to renew; an outage says nothing about the setup.
"""
from __future__ import annotations

from abc import abstractmethod
from typing import Any, ClassVar, Mapping, Optional, Union

import httpx

from flow_sdk.api.api_types.api_field import Sharing
from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef
from flow_sdk.sources import http
from flow_sdk.sources.base import CollectionSource
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.config import ChoiceEntry, SourceConfig, choice_id, config_field
from flow_sdk.sources.errors import AccessDenied, NotFound, Rejected, SourceError, is_transient
from flow_sdk.sources.families import EventChannel
from flow_sdk.sources.protocols import Choosing, EntryAnswering, Verdict, Verifiable
from flow_sdk.sources.values.items import CalendarAnswer, CalendarStatus, SourceItemSpec
from flow_sdk.sources.values.origin import CloudOrigin


class AccountCalendarConfig(SourceConfig):
    """What a calendar behind a sign-in is configured with."""

    #: A calendar's id; empty is the account's main one. Often a person's address, so it stays on this machine.
    calendar: Union[str, ChoiceEntry] = config_field("", sharing=Sharing.PRIVATE)
    #: Where the service's API is. Empty is its own host; a test names a loopback double.
    base_url: str = ""


class AccountCalendar(EventChannel, CollectionSource, EntryAnswering, Verifiable, Choosing):

    Config = AccountCalendarConfig
    #: The service as a person knows it, and the sign-in its calls use.
    service: ClassVar[str]
    sign_in: ClassVar[ConnectionRef]
    api_base: ClassVar[str]
    #: The account itself: what a sign-in is checked against when the row names a host of its own.
    account_path: ClassVar[str]
    #: What the main calendar is called in an entry's identity.
    main_calendar: ClassVar[str]
    #: Sent with every request.
    headers: ClassVar[Mapping[str, str]] = {}
    #: The service's words for "there is no such thing", beside a 404 and a 410.
    missing_codes: ClassVar[frozenset[str]] = frozenset()

    def __init__(self, binding: SourceBinding) -> None:
        super().__init__(binding)
        self._http: Optional[httpx.AsyncClient] = None

    @classmethod
    def connection_probe_url(cls, config):
        base = str((config or {}).get("base_url") or "").rstrip("/")
        return f"{base}/{cls.account_path}" if base else None

    @property
    def _picked(self) -> str:
        """The picked calendar's id; empty for the account's main one."""
        return choice_id(self.config.get("calendar"))

    def origin(self, key: str, *within: str) -> CloudOrigin:
        return super().origin(key, *(within or (self._picked or self.main_calendar,)))

    async def _open(self) -> None:
        self._http = http.client()

    async def _close(self) -> None:
        if self._http is not None:
            client, self._http = self._http, None
            await client.aclose()

    # ── a driver's half (beside ``_scan`` and ``_item``) ─────────────────────
    @abstractmethod
    async def _event(self, key: str) -> Optional[dict]:
        """One event as the service has it now; None when it is not on the calendar."""

    @abstractmethod
    async def _give(self, key: str, event: dict, answer: CalendarAnswer) -> dict:
        """Give the owner's ``answer`` on the event ``key``, telling the organizer; ``event`` as it then reads.
        ``key`` is ``event``'s own, or the series ``event`` is an occurrence of: a series is an event too."""

    @abstractmethod
    async def _calendars(self) -> list[dict]:
        """The account's calendars but the main one: ``{"id", "name"}``."""

    @abstractmethod
    async def _probe(self) -> None:
        """The smallest read of the chosen calendar's events."""

    # ── what every one of them does with it ──────────────────────────────────
    async def _lookup(self, key: str) -> Optional[dict]:
        try:
            return await self._event(key)
        except NotFound:
            return None

    async def answer_entry(
        self, target: CloudOrigin, answer: CalendarAnswer, *, whole_series: bool = False
    ) -> SourceItemSpec:
        self._require_writable()
        key = self._key_of(target)
        event = await self._lookup(key)
        if event is None:
            raise NotFound("This meeting is no longer on the calendar.", origin=target)
        entry = self._item(key, event).data
        if entry.status is CalendarStatus.CANCELLED:
            raise Rejected("This meeting was called off, so there is nothing to answer.")
        if entry.my_answer is None:
            raise Rejected("You are not invited to this meeting, so there is nothing to answer.")
        on = (whole_series and entry.series) or key
        return self._item(key, await self._give(on, event, answer))

    async def verify(self) -> Verdict:
        """Can this machine's sign-in read the chosen calendar?"""
        try:
            async with self:
                await self._probe()
        except NotFound:
            return Verdict(ready=False, detail=f"This {self.service} account has no such calendar. Pick another one, then verify the source.")
        except SourceError as exc:
            if is_transient(exc):
                raise  # no answer says nothing about the setup
            again = "" if self.credentials.token is None else f" Connect {self.service} again from this source."
            return Verdict(ready=False, detail=f"{exc}{again}")
        return Verdict(ready=True)

    async def choices(self, field: str) -> list[dict]:
        """The account's other calendars, by name. The main one is the empty field, so it is not listed."""
        return await self._calendars() if field == "calendar" else []

    # ── transport ───────────────────────────────────────────────────────────
    async def _call(
        self, method: str, path: str, params: Optional[Mapping[str, str]] = None, payload: Optional[dict] = None
    ) -> dict:
        """One call: a path under ``api_base``, or a whole URL the service gave. Its own words ride the error."""
        self._require_open()
        assert self._http is not None
        if self.credentials.token is None:
            raise AccessDenied(f"No {self.service} sign-in on this machine. Connect {self.service} to read this calendar.")
        base = str(self.config.get("base_url") or self.api_base).rstrip("/")
        response = await http.request(
            self._http,
            method,
            path if path.startswith("http") else f"{base}/{path}",
            params=params,
            json=payload,
            headers={"Authorization": f"Bearer {self.credentials.token.get_secret_value()}", **self.headers},
            ok_statuses=tuple(range(400, 600)),  # read below, with the words the service nests in its error
        )
        try:
            body: Any = response.json() if response.content else {}
        except ValueError:
            body = None
        if response.status_code >= 400:
            error = body.get("error") if isinstance(body, dict) else None
            error = error if isinstance(error, dict) else {}
            gone = response.status_code == 410 or error.get("code") in self.missing_codes
            raise http.error_for_status(
                404 if gone else response.status_code,
                "check the sign-in and the calendar",
                reason=str(error.get("message") or "")[:200],
                headers=response.headers,
                connection=self.sign_in,
            )
        if not isinstance(body, dict):
            raise Rejected(f"{self.service} answered with something other than an object")
        return body


__all__ = ["AccountCalendar", "AccountCalendarConfig"]
