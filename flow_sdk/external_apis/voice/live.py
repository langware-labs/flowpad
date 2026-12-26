"""A voice call on OpenAI's GPT-Live, held from the server — the call's control channel.

The provider carries the audio (a SIP leg from a phone carrier, or a browser's WebRTC peer); this
process holds only JSON. The session is complete when it is created (``session_config``) and cannot be
re-instructed later. A **sideband** socket (``client.live.sideband``) is then opened on it, and what comes
down that socket is translated to :class:`CallEvent` — the rest of the runtime never reads a provider event.

**The agent is the brain.** The session delegates to its client: the voice talks, and anything that needs
knowledge, records or an action it hands to us (``session.delegation.created``). That surfaces as a
``delegate`` event; the runtime runs it as an ordinary agent turn and hands the answer back with
:meth:`LiveCall.resolve`, which the voice reads as given.

**Sentences.** The provider sends each side's words in fragments with their times and never says that a
sentence is done, and the two sides overlap. Each side is grouped on its own: its sentence ends when that
side pauses for a second, when the voice asks the agent (the caller's), when the agent's answer follows (the
voice's), or with the call.

**Calls are created with the real key, server side.** A browser's SDP offer is posted by the server, and
the answer and the session id are handed back. The key never reaches the browser.
"""

from __future__ import annotations

import asyncio
import logging
import re
import textwrap
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches
from typing import Any, AsyncIterator, Iterator, Mapping, Optional

from websockets.exceptions import ConnectionClosed

from flow_sdk.sources.errors import NotFound, Rejected, SourceUnavailable
from flow_sdk.sources.http import error_for_status
from flow_sdk.sources.values.call import CallEvent, IncomingCall

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-live-1.2"
DEFAULT_VOICE = "marin"
#: A side that says nothing for this long has finished its sentence.
PAUSE_SECONDS = 1.0
#: The provider takes 500 tokens an append; this many characters stay under it in any language.
PART_CHARS = 800
#: The provider's own wording for text the voice must not rephrase.
READ_EXACTLY = "Read the following exactly, without an introduction or explanation: <say>{}</say>"
#: The voice speaks first. The language is named: left open, it picks one at random.
GREET = "Greet the caller now in English, in one short sentence, saying you are an AI assistant, then pause and listen."
OPEN_PLACED = (
    "Open the call now, in the language its purpose is written in: greet them, say you are an AI assistant and "
    "why you call, in one or two short sentences, then pause and listen."
)

#: Provider event → whose words it carries.
_SIDES = {"session.input_transcript.delta": "heard", "session.output_transcript.delta": "said"}


def session_config(config: Mapping[str, Any], *, instructions: str, placed: bool = False) -> dict:
    """The session a call runs with, whole: the source's model and voice (``config``), the agent's voice
    instructions, work handed to us, and the opening line. ``placed``: we called them."""
    return {
        "model": str(config.get("model") or "").strip() or DEFAULT_MODEL,
        "instructions": instructions,
        "delegation": {"type": "client"},
        "audio": {"output": {"voice": str(config.get("voice") or "").strip() or DEFAULT_VOICE}},
        "input": [{"role": "developer", "content": [{"type": "input_text", "text": OPEN_PLACED if placed else GREET}]}],
    }


def client_for(api_key: str, *, base_url: str = ""):
    """The OpenAI client a call is held with. ``base_url`` points a test at a loopback double."""
    from openai import AsyncOpenAI  # noqa: PLC0415 — not imported until a call needs it

    return AsyncOpenAI(api_key=api_key, **({"base_url": base_url} if base_url else {}))


def incoming(payload: Mapping[str, Any]) -> Optional[IncomingCall]:
    """A ``live.transport.incoming`` webhook as the call it rings, or ``None`` for any other event (a project
    may also subscribe to the older event, which rings for the same call).

    The SIP ``From`` is the caller and ``To`` the number they dialled — the account a source is found by.
    """
    if payload.get("type") != "live.transport.incoming":
        return None
    headers = sip_headers(payload)
    return IncomingCall(
        call_id=str((payload.get("data") or {}).get("session_id") or ""),
        caller=sip_user(headers.get("from", "")),
        dialed=sip_user(headers.get("to", "")),
        caller_name=sip_display(headers.get("from", "")),
    )


def sip_headers(payload: Mapping[str, Any]) -> dict[str, str]:
    """The SIP headers a webhook carries, by lowercased name."""
    return {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in (payload.get("data") or {}).get("sip_headers") or []}


def sip_user(value: str) -> str:
    """``"Ada" <sip:+14155550100@host>;tag=x`` → ``+14155550100``."""
    text = value.split("<", 1)[1].split(">", 1)[0] if "<" in value else value
    text = text.split(";", 1)[0].strip()
    for scheme in ("sips:", "sip:", "tel:"):
        if text.lower().startswith(scheme):
            text = text[len(scheme):]
    return text.split("@", 1)[0].strip()


def sip_display(value: str) -> str:
    return value.split("<", 1)[0].strip().strip('"') if "<" in value else ""


def authentic(headers: Mapping[str, str], body: bytes, secret: str) -> bool:
    """Whether a webhook delivery is OpenAI's (Standard Webhooks signature over the raw body)."""
    if not secret:
        return False
    from openai import AsyncOpenAI  # noqa: PLC0415

    try:
        AsyncOpenAI(api_key="unused", webhook_secret=secret).webhooks.verify_signature(body, dict(headers), secret=secret)
    except Exception:  # noqa: BLE001 — any failure to verify is "not authentic"
        return False
    return True


@contextmanager
def asking_openai() -> Iterator[None]:
    """OpenAI's errors as the source's own, in its own words: what whoever uses a source catches."""
    from openai import APIConnectionError, APIStatusError  # noqa: PLC0415

    try:
        yield
    except APIStatusError as exc:
        why = exc.body.get("message") if isinstance(exc.body, dict) else ""
        reason = f"OpenAI refused: {why or exc.message}"
        if exc.type == "insufficient_quota":  # sent as a 429, but waiting does not fix it: somebody must add credit
            raise Rejected(f"HTTP {exc.status_code} — {reason}") from exc
        raise error_for_status(exc.status_code, reason=reason, headers=exc.response.headers) from exc
    except APIConnectionError as exc:
        raise SourceUnavailable(f"OpenAI did not answer: {exc}") from exc


async def create(client, *, sdp: str, session: dict) -> tuple[str, str]:
    """Create a WebRTC call from a browser's SDP offer: ``(sdp answer, session id)``."""
    with asking_openai():
        made = await client.live.create(session=session, transport={"type": "webrtc", "sdp": sdp})
    return made.transport.sdp, made.session.id


async def accept(client, call: IncomingCall, *, session: dict) -> None:
    """Accept a SIP call that rang through the webhook, with the call's session."""
    with asking_openai():
        await client.live.sessions.accept(call.call_id, session={"type": "live", **session})


async def reject(client, call: IncomingCall) -> None:
    with suppress(NotFound), asking_openai():  # a caller who is gone already is refused
        await client.live.sessions.reject(call.call_id, status_code=603)


@dataclass
class _Sentence:
    """What one side is saying, so far."""

    side: str
    start_ms: int
    end_ms: int
    text: str = ""
    #: When its last words reached us (monotonic) — what its pause is measured from.
    at: float = field(default_factory=time.monotonic)

    @property
    def item_id(self) -> str:
        return f"{self.side}-{self.start_ms}"

    @property
    def complete(self) -> bool:
        return self.text.rstrip()[-1:] in tuple(".?!…")

    def add(self, delta: str, end_ms: int) -> None:
        # A new turn's first words come without a space before them.
        if self.text[-1:] in tuple(".?!…") and delta[:1].isalpha() and not delta[:1].islower():
            delta = f" {delta}"
        self.text, self.end_ms, self.at = self.text + delta, end_ms, time.monotonic()


def _words(text: str) -> str:
    """*text* by its words alone — how what we had the voice say is known in what it is heard saying."""
    return "".join(c for c in text.casefold() if c.isalnum())


class LiveCall:
    """One call's control channel — the ``CallSession`` for a GPT-Live session."""

    def __init__(self, client, call_id: str):
        self.client, self.call_id = client, call_id
        self._conn: Any = None
        #: What the provider's times count from: when the talk started, which is after the line opened (a browser
        #: takes seconds to connect). Set by the first words.
        self._started: Optional[datetime] = None
        self._opened = datetime.now(timezone.utc)
        self._saying: dict[str, _Sentence] = {}
        self._arrived: "asyncio.Queue[Optional[CallEvent]]" = asyncio.Queue()
        #: Texts the voice was told to say and has not begun: each is a sentence of its own.
        self._told = 0
        #: What ``say`` had it say, by the words, until heard back: whoever said it keeps it, so it is no news.
        self._echoes: list[str] = []
        #: Texts sent to the voice that it has not taken in yet, and when it took in the last (monotonic): it speaks
        #: within a pause of that.
        self._untaken = 0
        self._taken_at: Optional[float] = None
        #: The call is to end when nobody is talking (``finish``), and whether the provider was told.
        self._finishing = self._closing = False

    async def events(self) -> AsyncIterator[CallEvent]:
        async with self.client.live.sideband.connect(session_id=self.call_id) as conn:
            self._conn, self._opened = conn, datetime.now(timezone.utc)
            # The line is read beside whoever takes the events: storing a sentence takes time, and must not
            # pass for a pause in the talk.
            reader = asyncio.get_running_loop().create_task(self._read(conn))
            try:
                while (event := await self._arrived.get()) is not None:
                    yield event
                await reader  # a read that failed fails the call
            finally:
                self._conn = None
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
        yield CallEvent(kind="ended")

    async def _read(self, conn) -> None:
        """Read the line to its end, finishing each side's sentence as it pauses."""
        try:
            while True:
                since = [s.at for s in self._saying.values()] + ([self._taken_at] if self._taken_at else [])
                waits = [at + PAUSE_SECONDS - time.monotonic() for at in since]
                try:
                    async with asyncio.timeout(max(0.0, min(waits)) if waits else None):
                        more = self._take(await conn.recv())
                except TimeoutError:
                    more = True
                if not more:
                    return
                for sentence in list(self._saying.values()):
                    if time.monotonic() - sentence.at >= PAUSE_SECONDS:
                        self._finish(sentence.side)
                if self._taken_at and time.monotonic() - self._taken_at >= PAUSE_SECONDS:
                    self._taken_at = None
                await self._close_if_quiet()
        except ConnectionClosed as exc:
            # The line went away without a goodbye (a browser tab closed, a phone dropped): that
            # is how calls end, not a failure of this one.
            logger.info("[voice] call %s: the provider closed the line (%s)", self.call_id, exc)
        finally:
            for side in list(self._saying):
                self._finish(side)
            self._arrived.put_nowait(None)

    def _take(self, event) -> bool:
        """One provider event; ``False`` when it was the last."""
        if side := _SIDES.get(event.type):
            self._hear(side, event.delta, event.start_ms, event.end_ms)
        elif event.type == "session.delegation.created":
            self._finish("heard")  # the caller's words up to here are what is asked
            if not self._finishing:  # nobody will be there for the answer
                self._arrived.put_nowait(CallEvent(kind="delegate", ask_id=event.delegation.id))
        elif event.type == "session.instructions.appended":
            self._untaken, self._taken_at = max(0, self._untaken - 1), time.monotonic()
        elif event.type == "error":
            logger.warning("[voice] call %s: provider error %s: %s", self.call_id, event.error.code, event.error.message)
            self._untaken = 0  # it may have been a text of ours: nothing is waited for that may never be said
        elif event.type == "session.closed":
            logger.info("[voice] call %s: closed (%s)", self.call_id, event.reason)
            return False
        return True

    def _hear(self, side: str, delta: str, start_ms: int, end_ms: int) -> None:
        if self._started is None:
            self._started = max(self._opened, datetime.now(timezone.utc) - timedelta(milliseconds=end_ms))
        if side == "said" and self._told and (glued := re.fullmatch(r"(.*?[.?!…])(\s+\S.*)", delta)):
            # The end of one text and the start of the next, in one piece.
            for part in glued.groups():
                self._hear(side, part, start_ms, end_ms)
            return
        saying = self._saying.get(side)
        if saying is not None and (
            start_ms - saying.end_ms >= PAUSE_SECONDS * 1000
            or (side == "said" and self._told and saying.complete)
        ):
            self._finish(side)
            saying = None
        if saying is None:
            if not delta.strip():
                return
            saying = self._saying[side] = _Sentence(side, start_ms, end_ms)
            if side == "said":
                self._told = max(0, self._told - 1)
        saying.add(delta, end_ms)
        if side == "heard":
            self._arrived.put_nowait(CallEvent(kind="partial", text=saying.text, item_id=saying.item_id))

    def _finish(self, side: str) -> None:
        saying = self._saying.pop(side, None)
        if saying is None:
            return
        # A figure is not read the way it was written ("10:00"), so what comes back is near our words, not equal.
        if side == "said" and (ours := get_close_matches(_words(saying.text), self._echoes, n=1)):
            self._echoes.remove(ours[0])
            return
        # Never ahead of our clock, which stamps everything else in the conversation.
        began = min(datetime.now(timezone.utc), (self._started or self._opened) + timedelta(milliseconds=saying.start_ms))
        self._arrived.put_nowait(
            CallEvent(kind=side, text=" ".join(saying.text.split()), item_id=saying.item_id, began_at=began)
        )

    async def resolve(self, ask_id: str, answer: str) -> None:
        if not self._finishing:  # the last words were said
            await self._speak(answer, ask_id)

    async def say(self, text: str) -> None:
        self._echoes.append(_words(text))
        await self._speak(text, None)

    async def _speak(self, text: str, ask_id: Optional[str]) -> None:
        if self._conn is None:
            return
        self._told += 1
        for part in textwrap.wrap(text, PART_CHARS):
            self._untaken += 1
            await self._conn.send({"type": "session.instructions.append", "delegation_id": ask_id,
                                   "content": READ_EXACTLY.format(part)})

    async def finish(self) -> None:
        """End the call as a person does: what was given to say is said, whoever is talking finishes their sentence,
        then the line closes. The provider cuts what is still being spoken when it is told to close, and never says
        that it was heard; a second after the last words it has been."""
        self._finishing = True
        await self._close_if_quiet()

    async def _close_if_quiet(self) -> None:
        if self._finishing and not (self._closing or self._saying or self._untaken or self._taken_at):
            self._closing = True
            await self.hangup()

    async def hangup(self) -> None:
        """End the call now: the provider closes the line, and ``events`` ends with it."""
        try:
            if self._conn is not None:
                await self._conn.send({"type": "session.close"})
                return
            async with self.client.live.sideband.connect(session_id=self.call_id) as conn:
                await conn.send({"type": "session.close"})
                async for event in conn:
                    if event.type == "session.closed":
                        return
        except Exception:  # noqa: BLE001 — a call already gone is hung up
            logger.debug("[voice] hangup of %s failed", self.call_id, exc_info=True)


__all__ = [
    "DEFAULT_MODEL",
    "DEFAULT_VOICE",
    "LiveCall",
    "accept",
    "authentic",
    "client_for",
    "create",
    "incoming",
    "reject",
    "session_config",
    "sip_headers",
    "sip_user",
]
