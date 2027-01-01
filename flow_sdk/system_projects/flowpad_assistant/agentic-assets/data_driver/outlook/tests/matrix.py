"""The ``outlook`` source's case in the data source matrix: a stateful Graph mailbox over a loopback
socket, read and sent to with a doubled Microsoft connection token."""
from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from pydantic import SecretStr

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.testing.http import local_http_server

from .test_outlook_source import ME, _FakeGraph, _token, outlook


@contextmanager
def case(monkeypatch, tmp_path):
    monkeypatch.setattr(DataDriver.loaded("outlook"), "credentials_for", _token("graph-test-token"))
    graph = _FakeGraph()
    now = datetime.now(timezone.utc)
    for n, message in enumerate(graph.inbox):  # minutes old: inside the source's first window
        message["receivedDateTime"] = (now - timedelta(minutes=10 - n)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with local_http_server(graph) as base:
        monkeypatch.setattr(outlook, "GRAPH_API_BASE", base)
        yield {
            "config": {"address": ME},
            "min_items": 3,
            "send": {"to": "ada@x.test", "text": "matrix send", "subject": "Matrix"},
            "double": graph,
        }


class _Mailbox(_FakeGraph):
    """A mailbox whose change feed answers as Graph's does: a delta link returns only what arrived
    after it was handed out, and the next read can be made to fail once."""

    def __init__(self) -> None:
        super().__init__()
        self.inbox = []
        self.base = ""
        #: The status the next read of the feed answers, once.
        self.failing: int | None = None

    def _delta(self, params, headers):
        if self.failing is not None:
            status, self.failing = self.failing, None
            return status, json.dumps({"error": {"message": "the service is busy"}}).encode(), {"Content-Type": "application/json"}
        prefer = str(headers.get("Prefer") or "")
        size = int(prefer.rsplit("maxpagesize=", 1)[1]) if "maxpagesize=" in prefer else 50
        start = int(params.get("$skip") or str(params.get("$deltatoken") or "T0")[1:])
        page = self.inbox[start:start + size]
        feed = f"{self.base}/me/mailFolders/inbox/messages/delta"
        end = start + len(page)
        link = {"@odata.nextLink": f"{feed}?$skip={end}"} if end < len(self.inbox) else {"@odata.deltaLink": f"{feed}?$deltatoken=T{end}"}
        return 200, json.dumps({"value": page, **link}).encode(), {"Content-Type": "application/json"}


class Double:
    """outlook as a test double: one inbox on a loopback Graph, mail you can deliver into it as a
    person, and what the app sent. The token is the Microsoft connection's (``connector``)."""

    provider = "outlook"

    #: The stranger who writes in: an email address.
    sender = "ada@x.test"

    def __init__(self):
        self.mailbox = _Mailbox()
        self.config: dict = {"address": ME}
        self.fields: dict = {}
        self.secrets = {"token": "graph-test-token"}
        self._server = None

    def __enter__(self) -> "Double":
        self._server = local_http_server(self.mailbox)
        self.mailbox.base = self.config["base_url"] = self._server.__enter__()
        return self

    def __exit__(self, *exc) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.__exit__(*exc)

    async def credentials(self, _row) -> ResolvedSecrets:
        """The in-process stand-in for ``DataDriver.credentials_for``: the Microsoft connection's token."""
        return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr(self.secrets["token"]))

    def fail_next(self, status: int) -> None:
        """Graph answers the next read of the inbox's feed with ``status``, once."""
        self.mailbox.failing = status

    def deliver(self, text: str, *, sender: str, thread: str | None = None) -> dict:
        """Mail from ``sender`` received now: a conversation of its own, or with ``thread`` (a
        ``conversationId``) one more message in that conversation."""
        key = uuid.uuid4().hex[:12]
        message = {
            "id": f"G{key}", "internetMessageId": f"<{key}@x.test>", "conversationId": thread or f"C{key}",
            "subject": "Matrix", "receivedDateTime": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "isRead": False, "hasAttachments": False, "body": {"contentType": "text", "content": text},
            "from": {"emailAddress": {"name": "Ada", "address": sender}},
            "toRecipients": [{"emailAddress": {"name": "Me", "address": ME}}], "ccRecipients": [],
            "webLink": f"https://outlook.live.com/owa/?ItemID=G{key}",
        }
        self.mailbox.inbox.append(message)
        return {"external_id": message["internetMessageId"], "thread": message["conversationId"]}

    def _message(self, external_id: str) -> dict:
        return next(m for m in self.mailbox.inbox if m["internetMessageId"] == external_id)

    def read(self, external_id: str) -> None:
        self._message(external_id)["isRead"] = True

    def unread(self, external_id: str) -> bool:
        return not self._message(external_id)["isRead"]

    def sent(self) -> list[dict]:
        """Every message the mailbox sent, oldest first."""
        return [
            {
                "text": str((m.get("body") or {}).get("content") or ""),
                "subject": m.get("subject") or "",
                "to": [r["emailAddress"]["address"] for r in m.get("toRecipients") or []],
                "thread": m["conversationId"],
                "external_id": m["internetMessageId"],
            }
            for m in self.mailbox.sent
        ]
