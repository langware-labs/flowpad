"""One answer for the pages that ask the same thing at the same moment.

Every open page asks for itself when the server tells them all that something changed, so eleven pages in five
browsers sent eleven identical reads per event, and the first five ran side by side and slowed each other down (prod,
2026-12-25: about a quarter of the time spent on GETs). A read that is still running answers the identical ones that
arrive meanwhile.

Nobody is answered from before a change they were told of. A read is joined only while ``change_count`` stands where
it stood when that read started: no database write has ended since, and no page has been told anything -- a WebSocket
frame, or the answer to a call that is not a read. After a change the next request runs, and is the one to join.

Only pages share (they name themselves in ``X-Flow-Caller``): a CLI or an agent can change a file and read it back
without the server knowing. Only a complete JSON 200 is shared; a stream, a file or a failure sends the others to run
their own. Everything a request says is part of what makes it identical, but for the headers below.

Registered inside the gates, so each request is let in or refused on its own, and outside
``RequestTransactionMiddleware``, whose work is shared too.
"""

from __future__ import annotations

import asyncio

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from flow_sdk.api.api_types.messages import WSMessageType
from flow_sdk.cloud_client.caller import CALLER_HEADER
from flow_sdk.db.changes import change_count, note_change

_CALLER = CALLER_HEADER.encode()
#: Which window or browser asks (and its ``sec-ch-*`` hints). The gates have already read these, and the user is
#: always this machine's. An answer that does depend on the cookie says so in ``Vary``, and is not shared.
_WHO_ASKS = {_CALLER, b"referer", b"user-agent", b"cookie", b"accept-language"}
#: Terminal output says nothing about data, and flows all the time.
_TERMINAL = WSMessageType.PTY_OUTPUT_MSG.value


def _same_question(scope: Scope) -> tuple | None:
    """What two requests have in common when one answer serves both; None for a request that never shares."""
    if scope.get("method") != "GET" or not scope["path"].startswith("/api/"):
        return None
    if all(name != _CALLER for name, _ in scope["headers"]):
        return None
    said = frozenset((k, v) for k, v in scope["headers"] if k not in _WHO_ASKS and not k.startswith(b"sec-ch-"))
    # The page's key as the gate accepted it: it can come in the Referer, and ``nano-app/data`` answers by it.
    # The count last: after a change the same words are another question.
    return scope["path"], scope["query_string"], said, scope.get("state", {}).get("page_state_key"), change_count()


def _shareable(start: Message) -> bool:
    headers = {k.lower(): v for k, v in start.get("headers", ())}
    json_body = headers.get(b"content-type", b"").startswith(b"application/json")
    by_cookie = b"set-cookie" in headers or b"cookie" in headers.get(b"vary", b"").lower()
    return start["status"] == 200 and json_body and b"content-length" in headers and not by_cookie


class SharedReadMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        #: Each read that is running: its complete answer, None when it is not to be shared.
        self._running: dict[tuple, asyncio.Future[list[Message] | None]] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket" or scope.get("method") in ("POST", "PUT", "PATCH", "DELETE"):
            await self.app(scope, receive, _telling(send))
            return
        question = _same_question(scope)
        if question is None:
            await self.app(scope, receive, send)
            return
        running = self._running.get(question)
        if running is None:
            await self._run(question, scope, receive, send)
            return
        # Shielded: a page that leaves cancels its own wait, not the answer the others wait for.
        answer = await asyncio.shield(running)
        if answer is None:
            await self.app(scope, receive, send)
        for message in answer or ():
            await send(message)

    async def _run(self, question: tuple, scope: Scope, receive: Receive, send: Send) -> None:
        read = self._running[question] = asyncio.get_running_loop().create_future()
        said: list[Message] = []

        def settle(answer: list[Message] | None) -> None:
            if not read.done():
                read.set_result(answer)
                del self._running[question]

        async def recorded(message: Message) -> None:
            if message["type"] == "http.response.start" and not _shareable(message):
                settle(None)
            if not read.done():
                said.append(message)
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    settle(said)
            await send(message)

        try:
            await self.app(scope, receive, recorded)
        finally:
            settle(None)  # it failed, or its page left before the answer was complete


def _telling(send: Send) -> Send:
    async def told(message: Message) -> None:
        if _TERMINAL not in (message.get("text") or "")[:1000]:
            note_change()
        await send(message)

    return told
