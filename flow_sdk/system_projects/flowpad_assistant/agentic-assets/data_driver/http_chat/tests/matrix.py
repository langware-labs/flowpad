"""The ``http_chat`` source's case in the data source matrix, and the ``Double`` the channel suite drives.

Nothing is fetched — its messages are the requests the deployment's ``chat`` endpoint pushes in
(``events_from_request``; ``tests/api/test_http_chat_channel.py`` drives that end to end) — so a sync
ingests none. A send is said to a caller, and starts a conversation of theirs.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Optional

from flow_sdk.api.api_types.identifier import mint_uuid

COMPLETIONS = "v1/chat/completions"


class Double:
    """http_chat as a test double: the callers of a deployment's ``chat`` endpoint. ``deliver`` is the
    request a caller makes (OpenAI chat, streamed, so the endpoint answers as soon as the message is on the
    channel), with the caller's own ``metadata.message_id`` — what makes a repeated request the same
    message. Nothing webhooks this channel: ``take`` makes the request on the endpoint's real route, with
    the caller the endpoint would have authenticated. ``sent`` is what a caller reads back from it."""

    provider = "http_chat"
    #: The stranger who writes in: the caller the endpoint authenticated.
    sender = "caller-alice"

    def __init__(self) -> None:
        self.deployment_id = str(mint_uuid())
        self.config: dict = {"deployment_id": self.deployment_id}
        self.fields: dict = {"account_key": self.deployment_id}
        self._conversations: dict[str, str] = {}  # caller → the conversation they are in
        self._asked: dict[tuple[str, str], Any] = {}  # (caller, conversation) → the endpoint it was asked on
        self._delivered = 0

    def __enter__(self) -> "Double":
        return self

    def __exit__(self, *exc) -> None:
        return None

    async def credentials(self, _row):
        """The endpoint authenticates its callers: the channel itself reads with no credentials."""
        from flow_sdk.sources.credentials import ResolvedSecrets  # noqa: PLC0415

        return ResolvedSecrets()

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """The request ``sender`` makes to say ``text``: in ``thread`` (a delivered ``thread``), else in the
        one conversation they keep. ``caller`` is who the endpoint authenticated, never part of the body."""
        conversation = thread.rpartition(":")[2] if thread else self._conversations.setdefault(sender, str(mint_uuid()))
        self._delivered += 1
        external_id = f"req-{self._delivered}"
        body = {"model": "agent", "stream": True, "messages": [{"role": "user", "content": text}],
                "metadata": {"conversation_id": conversation, "message_id": external_id}}
        return {
            "external_id": external_id, "thread": f"{sender}:{conversation}", "caller": sender,
            "path": COMPLETIONS, "body": json.dumps(body).encode(), "headers": {"content-type": "application/json"},
        }

    async def take(self, source: Any, delivered: dict) -> None:
        """The caller's request reaches the deployment's endpoint: its route puts the message on ``source``."""
        endpoint = _endpoint(source)
        conversation = json.loads(delivered["body"])["metadata"]["conversation_id"]
        self._asked[(delivered["caller"], conversation)] = endpoint
        response = await _request(endpoint, "POST", delivered["path"], delivered["caller"], delivered["body"], delivered["headers"])
        if response.status_code != 200:
            raise RuntimeError(f"the chat endpoint answered {response.status_code}: {bytes(response.body).decode()}")

    def sent(self) -> list[dict]:
        """Every answer the callers can read back (``GET v1/conversations/<id>``), by conversation."""
        return _wait(self._answers())

    async def _answers(self) -> list[dict]:
        out = []
        for (caller, conversation), endpoint in self._asked.items():
            response = await _request(endpoint, "GET", f"v1/conversations/{conversation}", caller)
            for message in json.loads(bytes(response.body)).get("messages") or ():
                if message["role"] == "assistant":
                    out.append({"text": message["content"], "to": caller, "thread": f"{caller}:{conversation}"})
        return out


def _endpoint(source: Any) -> SimpleNamespace:
    """The deployment's ``chat`` endpoint, as far as its route reads one: the channel behind it."""
    return SimpleNamespace(id=str(mint_uuid()), parent_type_id="",
                           backend=SimpleNamespace(type="channel", data_source_id=str(source.id)))


async def _request(endpoint: Any, method: str, path: str, caller: str, body: bytes = b"", headers: Optional[dict] = None):
    from starlette.requests import Request  # noqa: PLC0415

    from flow_sdk.server.routes.service_channel import channel_http  # noqa: PLC0415

    async def receive() -> dict:
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {"type": "http", "method": method, "path": f"/{path}", "query_string": b"",
             "headers": [(k.lower().encode(), str(v).encode()) for k, v in (headers or {}).items()]}
    return await channel_http(Request(scope, receive), endpoint, path, caller)


def _wait(work) -> Any:
    """``work`` to its end, from code that cannot await it: on the running loop's thread it would never
    run, so it gets a loop of its own on another."""
    done: dict = {}

    def run() -> None:
        try:
            done["value"] = asyncio.run(work)
        except BaseException as exc:  # noqa: BLE001 — handed to the caller
            done["error"] = exc

    thread = threading.Thread(target=contextvars.copy_context().run, args=(run,))
    thread.start()
    thread.join()
    if "error" in done:
        raise done["error"]
    return done["value"]


@contextmanager
def case(monkeypatch, tmp_path):
    yield {
        "config": {"deployment_id": str(mint_uuid())},
        "min_items": 0,
        "send": {"to": "local", "text": "matrix send"},
    }
