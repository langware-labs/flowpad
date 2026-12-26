"""``FakeLive`` — OpenAI's live sessions, their sideband socket and its audio endpoints on a loopback port.

A voice source is tested against this the way a mail source is tested against a loopback IMAP: the
real SDK talks to it (``base_url``), so the call is created, accepted, held and hung up through the
same code a live call runs. It plays one scripted caller per call, as the provider does — in fragments,
with their times, and never saying that a sentence is done:

1. the voice starts greeting, and the caller speaks ``utterance`` over it;
2. the voice asks its client (the request carries no text), says a filler, and waits for the answer;
3. it reads the answer out and the caller hangs up.

``talks_over``: the caller says this while the answer is being read. ``talks_on``: and this while the agent
works. ``drops``: the line dies while the agent works. What the client sent is kept (``requests``, ``frames``),
what the voice said on calls that ran their course and what it was told to say, once said to its end
(``spoken``): a client that closes the call cuts what is being said, as the provider does.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import Any, Optional

GREETING = "Hello, how can I help?"
FILLER = "Let me check that."
#: How long the voice takes to begin what it is told to say, and between its two halves.
BREATH = 0.1
SDP_ANSWER = "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=fake-answer\r\n"


class FakeLive:
    def __init__(self):
        self.utterance = "What is on my plate today?"
        self.talks_over = ""
        self.talks_on = ""
        self.drops = False
        #: The account the key belongs to is refused (a call then cannot be taken).
        self.refuses = False
        self.requests: list[tuple[str, str]] = []
        self.frames: list[dict] = []
        #: Each call's session, as created or accepted — the instructions the voice was given.
        self.sessions: list[dict] = []
        self.spoken: list[str] = []
        self._calls = 0
        self._runner: Any = None
        self.base_url = ""

    async def __aenter__(self) -> "FakeLive":
        from aiohttp import web  # noqa: PLC0415

        app = web.Application()
        app.router.add_post("/v1/live/sessions", self._create)
        app.router.add_get("/v1/live/sessions/{session_id}/attach", self._attach)
        app.router.add_post("/v1/live/sessions/{session_id}/{verb}", self._verb)
        app.router.add_post("/v1/audio/transcriptions", self._transcribe)
        app.router.add_post("/v1/chat/completions", self._speech)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # noqa: SLF001 — the only way to read an ephemeral port
        self.base_url = f"http://127.0.0.1:{port}/v1"
        return self

    async def __aexit__(self, *exc) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    def verbs(self) -> list[str]:
        """The call-control verbs the client used, in order (``create``, ``accept``, ``attach`` …)."""
        return [verb for verb, _ in self.requests]

    # ── HTTP ────────────────────────────────────────────────────────────────
    async def _create(self, request):
        from aiohttp import web  # noqa: PLC0415

        body = await request.json()
        self._calls += 1
        self.requests.append(("create", body["transport"]["sdp"]))
        self.sessions.append(body["session"])
        if self.refuses:
            return web.json_response({"error": {"message": "This key may not start calls."}}, status=403)
        return web.json_response({"session": {"id": f"live_fake{self._calls}", "model": body["session"]["model"], "status": "active"},
                                  "transport": {"type": "webrtc", "sdp": SDP_ANSWER}})

    async def _verb(self, request):
        from aiohttp import web  # noqa: PLC0415

        verb = request.match_info["verb"]
        self.requests.append((verb, request.match_info["session_id"]))
        if verb == "accept":
            self.sessions.append((await request.json())["session"])
        if self.refuses:
            return web.json_response({"error": {"message": "The caller is gone."}}, status=404)
        return web.json_response({})

    async def _transcribe(self, request):
        from aiohttp import web  # noqa: PLC0415

        await request.read()
        self.requests.append(("transcribe", ""))
        return web.json_response({"text": self.utterance})

    async def _speech(self, request):
        from aiohttp import web  # noqa: PLC0415

        body = await request.json()
        text = body["messages"][-1]["content"].split("<text>", 1)[1].removesuffix("</text>")
        self.requests.append(("speech", text))
        self.spoken.append(text)
        clip = base64.b64encode(b"ID3" + text.encode()).decode()
        return web.json_response({"id": "c", "object": "chat.completion", "created": 0, "model": body["model"], "choices": [
            {"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": None, "audio": {"id": "a", "data": clip, "transcript": text, "expires_at": 0}}}]})

    # ── the sideband ────────────────────────────────────────────────────────
    async def _attach(self, request):
        from aiohttp import web  # noqa: PLC0415

        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.requests.append(("attach", request.match_info["session_id"]))
        line = _Line(ws, self.frames, self.spoken)
        # The call runs its course, or ends when the client closes it.
        tasks = [asyncio.get_running_loop().create_task(t) for t in (self._talk(line, request), line.read())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await ws.close()
        return ws

    async def _talk(self, line: "_Line", request) -> None:
        await line.send({"type": "session.started", "session": {"id": request.match_info["session_id"]}})
        greeting, asking = line.sentence("output", GREETING, at=0), line.sentence("input", self.utterance, at=600)
        await greeting.half()
        await asking.half()
        await greeting.rest()
        await asking.rest()
        await line.send({"type": "session.delegation.created", "delegation": {"id": "dlg_1"}, "offset_ms": asking.end_ms})
        await line.sentence("output", FILLER, at=asking.end_ms + 1000).whole()
        if self.talks_on:
            more = line.sentence("input", self.talks_on, at=line.spoken_ms)
            await more.half()
            await asyncio.sleep(3 * BREATH)  # the agent has answered by now
            await more.rest()
        if self.drops:
            request.transport.abort()  # no goodbye: the socket is just gone
            return
        told = await line.told()
        async with line.voice:
            answer = line.sentence("output", told)
            await answer.half()
            if self.talks_over:
                await line.sentence("input", self.talks_over, at=answer.end_ms).whole()
            await answer.rest()
        self.spoken += [GREETING, FILLER, answer.text]
        await line.send({"type": "session.closed", "reason": "remote_hangup"})


class _Line:
    """One call's sideband: sentences out in fragments, each stamped with its time on the call."""

    def __init__(self, ws, frames: list[dict], spoken: list[str]):
        self.ws, self.frames, self.spoken = ws, frames, spoken
        #: The voice says one thing at a time.
        self.voice = asyncio.Lock()
        #: When the voice's last sentence ends.
        self.spoken_ms = 0
        self._told: "asyncio.Queue[str]" = asyncio.Queue()

    async def send(self, event: dict) -> None:
        await self.ws.send_json({"event_id": "e", **event})

    async def read(self) -> None:
        saying: list[asyncio.Task] = []
        try:
            async for msg in self.ws:
                frame = json.loads(msg.data)
                self.frames.append(frame)
                if frame["type"] == "session.instructions.append":
                    text = frame["content"].split("<say>", 1)[1].split("</say>", 1)[0]
                    await self.send({"type": "session.instructions.appended"})
                    if frame["delegation_id"] is None:  # not the answer it waits for: said at once
                        saying.append(asyncio.get_running_loop().create_task(self._say(text)))
                    else:
                        self._told.put_nowait(text)
                elif frame["type"] == "session.close":
                    await self.send({"type": "session.closed", "reason": "close_requested"})
                    return
        finally:
            for task in saying:
                task.cancel()

    async def _say(self, text: str) -> None:
        async with self.voice:
            await asyncio.sleep(BREATH)
            sentence = self.sentence("output", text)
            await sentence.half()
            await asyncio.sleep(BREATH)
            await sentence.rest()
            self.spoken.append(text)

    async def told(self) -> str:
        """The agent's answer, as the client hands it over."""
        return await self._told.get()

    def sentence(self, side: str, text: str, *, at: Optional[int] = None) -> "_Spoken":
        """One side's sentence from *at* (ms into the call); by default right behind the voice's last."""
        return _Spoken(self, side, text, self.spoken_ms if at is None else at)


class _Spoken:
    """One sentence, sent word by word, a fifth of a second each. As the provider does, its first word
    comes with no space before it."""

    def __init__(self, line: _Line, side: str, text: str, at: int):
        self.line, self.side, self.text, self.end_ms = line, side, text, at
        words = text.split(" ")
        self._words = [words[0], *(f" {w}" for w in words[1:])]

    async def half(self) -> None:
        await self._say(max(1, len(self._words) // 2))

    async def rest(self) -> None:
        await self._say(len(self._words))

    whole = rest

    async def _say(self, count: int) -> None:
        for word in self._words[:count]:
            start, self.end_ms = self.end_ms, self.end_ms + 200
            await self.line.send({"type": f"session.{self.side}_transcript.delta", "delta": word, "start_ms": start, "end_ms": self.end_ms})
        del self._words[:count]
        if self.side == "output":
            self.line.spoken_ms = self.end_ms


def sign(body: bytes, secret: str) -> dict[str, str]:
    """Standard Webhooks headers for ``body`` under ``secret`` (``whsec_<base64>``) — what OpenAI sends."""
    import hashlib  # noqa: PLC0415
    import hmac  # noqa: PLC0415

    webhook_id, ts = "wh_1", str(int(time.time()))
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{webhook_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    return {"webhook-id": webhook_id, "webhook-timestamp": ts, "webhook-signature": "v1," + base64.b64encode(mac).decode()}


def incoming_call(session_id: str, *, caller: str, dialled: str, number_header: str = "",
                  extra_headers: Optional[dict[str, str]] = None) -> dict:
    """A ``live.transport.incoming`` webhook body, as OpenAI posts it for a SIP call. ``extra_headers``
    are the custom ones the bridging TwiML put on the leg (Twilio passes a SIP URI's ``X-`` params)."""
    headers = [{"name": "From", "value": f"sip:{caller}@pstn.twilio.com"},
               {"name": "To", "value": f"sip:{dialled}@sip.api.openai.com"},
               {"name": "Call-ID", "value": f"sip-{session_id}"}]
    if number_header:
        headers.append({"name": "X-Flow-Number", "value": number_header})
    headers.extend({"name": k, "value": v} for k, v in (extra_headers or {}).items())
    return {"object": "event", "id": f"evt_{session_id}", "type": "live.transport.incoming", "created_at": 1750287018,
            "data": {"type": "sip", "session_id": session_id, "sip_headers": headers}}


__all__ = ["FILLER", "GREETING", "SDP_ANSWER", "FakeLive", "incoming_call", "sign"]
