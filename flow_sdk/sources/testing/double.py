"""The one interface a channel's fake server implements — its ``Double`` in ``tests/matrix.py``.

The shared channel suite (``flow_sdk.ingest.channel_suite``) drives every channel through this interface and
nothing else, so a case is written once. ``ChannelDouble`` is what every channel's double has; the rest are
what a double adds when its channel declares the capability the suite then tests (``docs/message_channels.md``).
"""

from __future__ import annotations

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
class Removing(Protocol):
    """Somebody deletes a message at the provider. A channel that sees deletes has it."""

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


__all__ = ["CallDouble", "CallLine", "ChannelDouble", "Editing", "Failing", "Removing", "Taking"]
