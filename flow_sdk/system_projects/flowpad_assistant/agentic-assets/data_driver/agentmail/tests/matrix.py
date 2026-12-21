"""The ``agentmail`` source's case in the data source matrix: an inbox over a loopback AgentMail API."""
from __future__ import annotations

import base64
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote

from pydantic import SecretStr

from flow_sdk.ingest.testing import local_http_server
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets

from .test_agentmail_source import INBOX, MSG, _AgentMail


@contextmanager
def case(monkeypatch, tmp_path):
    monkeypatch.setattr("flow_sdk.cli.auth.secrets.read_secret", lambda name: "am_test")  # the key is a machine secret, never config
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    fake = _AgentMail([{**MSG, "timestamp": now}])
    with local_http_server(fake) as base:
        yield {
            "config": {"inbox": INBOX, "base_url": base},
            "fields": {"account_key": INBOX},
            "min_items": 1,
            "send": {"to": "someone@example.com", "text": "matrix send", "subject": "Matrix"},
        }


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class _Inbox:
    """One AgentMail inbox over loopback: listed by page token, written to by send and reply, with
    what WE sent kept in the listing as ours (``from`` is the inbox), as AgentMail does."""

    def __init__(self, inbox: str, key: str) -> None:
        self.inbox, self.key, self.messages, self.outbox = inbox, key, [], []
        #: attachment_id → bytes, behind a signed URL on this same server.
        self.blobs: dict[str, bytes] = {}
        self.base = ""
        #: The statuses the next listings answer, one each, before the inbox is read again.
        self.failures: list[int] = []

    def __call__(self, path, headers):
        route, _, query = path.partition("?")
        params = {k: v[0] for k, v in parse_qs(query).items()}
        body = json.loads(headers["_body"]) if headers.get("_body") else {}
        if route.startswith("/signed/") and route[len("/signed/"):] in self.blobs:
            return 200, self.blobs[route[len("/signed/"):]], {"Content-Type": "application/octet-stream"}
        if headers.get("Authorization") != f"Bearer {self.key}":
            return self._json(401, {"error": "bad key"})
        if "/attachments/" in route:
            attachment_id = unquote(route.rsplit("/attachments/", 1)[1])
            if attachment_id not in self.blobs:
                return self._json(404, {"error": "no such attachment"})
            return self._json(200, {"attachment_id": attachment_id, "download_url": f"{self.base}/signed/{attachment_id}"})
        if route.endswith("/messages/send") or route.endswith("/reply"):
            answered = unquote(route.split("/messages/")[1][: -len("/reply")]) if route.endswith("/reply") else ""
            parent = next((m for m in self.messages if m["message_id"] == answered), None)
            if answered and parent is None:
                return self._json(404, {"error": "no such message"})
            thread = parent["thread_id"] if parent else f"t-{uuid.uuid4().hex[:8]}"
            sent = {"message_id": f"<out-{uuid.uuid4().hex[:8]}@agentmail.to>", "thread_id": thread, "timestamp": _now(), "created_at": _now(),
                    "from": self.inbox, "to": list(body.get("to") or ([parent["from"]] if parent else [])),
                    "subject": body.get("subject") or (parent or {}).get("subject") or "", "preview": body.get("text") or ""}
            self.messages.append(sent)
            files = [{"name": a["filename"], "media_type": a["content_type"], "bytes": base64.b64decode(a["content"])} for a in body.get("attachments") or []]
            self.outbox.append({"to": ",".join(sent["to"]), "text": body.get("text"), "thread": thread,
                                "external_id": sent["message_id"], **({"files": files} if files else {})})
            return self._json(200, {"message_id": sent["message_id"], "thread_id": thread})
        if self.failures:
            return self._json(self.failures.pop(0), {"error": "the service failed"})
        # Newest first BY `timestamp` (the mail's own Date), as AgentMail lists an inbox — not by
        # `created_at`, when it arrived: mail delivered late sits below mail that was read before it.
        start, limit = int(params.get("page_token") or 0), int(params.get("limit") or 25)
        page = sorted(self.messages, key=lambda m: m["timestamp"], reverse=True)[start:start + limit]
        more = start + limit < len(self.messages)
        return self._json(200, {"messages": page, **({"next_page_token": str(start + limit)} if more else {})})

    @staticmethod
    def _json(status: int, reply: dict):
        return status, json.dumps(reply).encode(), {"Content-Type": "application/json"}


class Double:
    """agentmail as a test double: a loopback inbox you can write into, and what was sent from it.
    The key is a machine secret (``ingest_api.agentmail``) — never config."""

    provider = "agentmail"

    #: The outsider who writes in.
    sender = "outsider@example.com"

    def __init__(self):
        self.inbox_address = f"matrix-{uuid.uuid4().hex[:8]}@agentmail.to"
        self.secrets = {"api_key": "am_test"}
        self.inbox = _Inbox(self.inbox_address, self.secrets["api_key"])
        self.config: dict = {}
        self.fields = {"account_key": self.inbox_address}
        self._server = None

    def __enter__(self) -> "Double":
        self._server = local_http_server(self.inbox)
        self.inbox.base = self._server.__enter__()
        self.config = {"inbox": self.inbox_address, "base_url": self.inbox.base}
        return self

    def __exit__(self, *exc):
        if self._server is not None:
            self._server.__exit__(*exc)
            self._server = None

    async def credentials(self, _row) -> ResolvedSecrets:
        """The in-process stand-in for ``DataDriver.credentials_for``: the key, as the machine secret holds it."""
        return ResolvedSecrets(shape=AuthShape.SECRETS, values={k: SecretStr(v) for k, v in self.secrets.items()})

    def fail_next(self, status: int) -> None:
        """The next listing answers ``status``, once."""
        self.inbox.failures.append(status)

    def deliver(self, text: str, *, sender: str, thread=None, files=(), dated=None) -> dict:
        """An inbound message, arriving now; ``files`` (``{name, media_type, bytes}``) are listed as its
        attachments. ``dated`` is the mail's own Date when it is older than its arrival."""
        message_id = f"<in-{uuid.uuid4().hex[:8]}@example.com>"
        thread_id = thread or f"t-{uuid.uuid4().hex[:8]}"
        attachments = []
        for f in files:
            attachment_id = f"att-{uuid.uuid4().hex[:8]}"
            self.inbox.blobs[attachment_id] = f["bytes"]
            attachments.append({"attachment_id": attachment_id, "filename": f["name"], "content_type": f["media_type"],
                                "size": len(f["bytes"]), "content_disposition": "attachment"})
        self.inbox.messages.append({"message_id": message_id, "thread_id": thread_id, "timestamp": dated or _now(), "created_at": _now(), "from": sender,
                                    "to": [self.inbox_address], "subject": "Hello", "preview": text,
                                    **({"attachments": attachments} if attachments else {})})
        return {"external_id": message_id, "thread": thread_id}

    def sent(self) -> list[dict]:
        return list(self.inbox.outbox)
