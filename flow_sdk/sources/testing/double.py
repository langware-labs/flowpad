"""The one interface a channel's fake server implements — its ``Double`` in ``tests/matrix.py``.

The shared suites (``flow_sdk.ingest.channel_suite`` for messages, ``event_suite`` for calendars) drive every
channel through this interface and nothing else, so a case is written once. ``ChannelDouble`` / ``EventDouble``
is what every double of its kind has; the rest are what a double adds when its channel declares the capability
the suite then tests (``docs/message_channels.md``, ``docs/event_channels.md``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional, Protocol, runtime_checkable


@runtime_checkable
class ChannelDouble(Protocol):
    """A provider you can write into and read what we sent to. Entered as a context manager.

    ``deliver`` answers ``{"external_id", "thread"}``; a channel that is pushed to adds
    ``{"path", "body", "headers"}`` — the delivery the provider would make, for the caller to hand the
    driver. ``sent`` is every message we sent, oldest first, each with its ``"text"``."""

    provider: str
    #: The stranger who writes in, in the channel's own address form.
    sender: str
    config: dict
    fields: dict

    def __enter__(self) -> "ChannelDouble": ...
    def __exit__(self, *exc: Any) -> None: ...
    async def credentials(self, row: Any) -> Any: ...
    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict: ...
    def sent(self) -> list[dict]: ...


@runtime_checkable
class Failing(Protocol):
    """The provider answers the next read with ``status`` (503, 429), once. Every channel that reads has it."""

    def fail_next(self, status: int) -> None: ...


@runtime_checkable
class Reading(Protocol):
    """The owner's own read state at the provider. A channel that polls, keeps messages unread and says what is read
    has it."""

    def read(self, external_id: str) -> None: ...
    def unread(self, external_id: str) -> bool: ...


@runtime_checkable
class Removing(Protocol):
    """Somebody deletes a message, or an event, at the provider. A channel that sees deletes has it."""

    def remove(self, external_id: str) -> Optional[dict]: ...


@runtime_checkable
class Editing(Protocol):
    """Somebody edits a message at the provider. A channel that sees edits has it."""

    def edit(self, external_id: str, text: str) -> Optional[dict]: ...


@runtime_checkable
class Taking(Protocol):
    """The delivery reaches the application through a door of the channel's own (an HTTP chat request goes
    through its endpoint, not the webhook route): the double carries it there."""

    async def take(self, source: Any, delivered: dict) -> None: ...


class CallLine(Protocol):
    """The voice provider's side of a call, which a case steers and reads."""

    #: What the caller asks on every call.
    utterance: str
    #: What the voice said on calls that ran their course, in order, and what it was told to say, once said whole.
    spoken: list[str]
    #: On a line that is live: the caller says this while the answer is being spoken.
    talks_over: str
    #: On a line that is live: and this while the agent works, still talking when it answers.
    talks_on: str
    #: On a line that is live: it goes dead while the agent works.
    drops: bool


@runtime_checkable
class CallDouble(Protocol):
    """A line somebody can call, for a channel whose capabilities declare ``calls``. Entered with
    ``async with``. ``offer`` is what a caller starts a call with; ``ring`` places one and answers the
    ``IncomingCall`` the runtime is handed."""

    provider: str
    sender: str
    config: dict
    fields: dict
    fake: CallLine
    #: The call's audio is kept as files on its messages.
    keeps_audio: bool

    async def __aenter__(self) -> "CallDouble": ...
    async def __aexit__(self, *exc: Any) -> None: ...
    async def credentials(self, row: Any) -> Any: ...
    def offer(self) -> dict: ...
    async def ring(self, driver: Any, row: Any) -> Any: ...


@runtime_checkable
class EventDouble(Protocol):
    """A calendar somebody else can write into. Entered as a context manager.

    Whatever happens on it answers ``{"external_id"}``; a calendar with a door of its own (``Taking``) adds what
    its ``take`` needs. An event lasts an hour, or one day when it is ``all_day``."""

    provider: str
    #: Who invites the calendar's owner: an address.
    organizer: str
    config: dict
    fields: dict

    def __enter__(self) -> "EventDouble": ...
    def __exit__(self, *exc: Any) -> None: ...
    async def credentials(self, row: Any) -> Any: ...
    def add(self, title: str, start: datetime, *, all_day: bool = False) -> dict:
        """The calendar's owner makes an event there."""
        ...

    def invite(self, title: str, start: datetime) -> dict:
        """The organizer invites the owner."""
        ...


@runtime_checkable
class Moving(Protocol):
    """An event's organizer renames it or moves it. A calendar that sees edits has it."""

    def change(self, external_id: str, *, title: str = "", start: Optional[datetime] = None) -> dict: ...


@runtime_checkable
class CallingOff(Protocol):
    """An event's organizer calls it off. A calendar that shows cancelled meetings has it."""

    def call_off(self, external_id: str) -> dict: ...


@runtime_checkable
class Repeating(Protocol):
    """The owner makes an event that repeats daily, ``times`` times: ``{"external_id", "occurrences": [ids]}``.
    ``invited``: the organizer makes it and invites the owner. The series is an event too: an answer on it is every
    occurrence's."""

    def repeat(self, title: str, start: datetime, times: int, *, invited: bool = False) -> dict: ...


@runtime_checkable
class Outside(Protocol):
    """The provider's own side of a calendar that is not Flowpad's: it lists in pages, and it is where an answer goes."""

    #: The most events one page of a listing carries; a case makes it small.
    page: int

    def fail_on_page(self, status: int, page: int) -> None:
        """The next listing answers its pages before ``page`` (0: the first) and that one with ``status``, once."""
        ...

    def told(self, external_id: str) -> str:
        """What the organizer was last told the owner answers (``CalendarAnswer``); ``""``: nothing."""
        ...


__all__ = [
    "CallDouble",
    "CallLine",
    "CallingOff",
    "ChannelDouble",
    "Editing",
    "EventDouble",
    "Failing",
    "Moving",
    "Outside",
    "Reading",
    "Removing",
    "Repeating",
    "Taking",
]
