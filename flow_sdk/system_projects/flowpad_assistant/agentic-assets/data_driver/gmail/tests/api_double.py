"""``gmail`` signed in with Google, as a test double: the part of the Gmail REST API the driver uses, on a
loopback socket over one mailbox of labelled messages and the history of what changed in it."""
from __future__ import annotations

import base64
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime, make_msgid, parsedate_to_datetime
from typing import Optional, Sequence
from urllib.parse import parse_qs, urlsplit

from pydantic import SecretStr

from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.testing.http import local_http_server

from .test_gmail_source import ADDRESS

TOKEN = "google-test-token"


class Mailbox:
    """Messages by id, each ``{thread, labels, raw, at}``; ``history`` holds ``(number, kind, id, labels)``."""

    def __init__(self) -> None:
        self.messages: dict[str, dict] = {}
        self.history: list[tuple[int, str, str, list]] = []
        #: The oldest change still known; a read from before it is a 404, as Google answers after a week or so.
        self.known_since = 0
        self.number = 100
        self.sent: list[EmailMessage] = []
        self.calls: list[str] = []
        #: The next call answers this ``(status, reason, message)``, once.
        self.failing: Optional[tuple[int, str, str]] = None

    def _record(self, kind: str, id_: str, labels: Sequence[str] = ()) -> None:
        self.number += 1
        self.history.append((self.number, kind, id_, list(labels)))

    def deliver(self, raw: bytes, thread: str, *, labels: Sequence[str] = ("INBOX", "UNREAD")) -> str:
        """``thread`` in decimal, as the driver names it."""
        id_ = uuid.uuid4().hex[:16]
        at = parsedate_to_datetime(BytesParser().parsebytes(raw, headersonly=True)["Date"].replace("-0000", "+0000")).timestamp()
        self.messages[id_] = {"thread": f"{int(thread):x}", "labels": set(labels), "raw": raw, "at": at}
        self._record("messagesAdded", id_)
        return id_

    def label(self, id_: str, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        """What reading, archiving or deleting a message in Gmail does to it."""
        self.messages[id_]["labels"] = (self.messages[id_]["labels"] | set(add)) - set(remove)
        for kind, labels in (("labelsAdded", add), ("labelsRemoved", remove)):
            if labels:
                self._record(kind, id_, labels)

    def named(self, message_id: str) -> Optional[str]:
        return next((i for i, m in self.messages.items() if _header(m["raw"], "Message-ID") == message_id), None)

    # ── the wire ────────────────────────────────────────────────────────────
    def __call__(self, url: str, headers) -> tuple[int, bytes, dict]:
        parts, method = urlsplit(url), str(headers.get("_method") or "GET")
        asked = {k: v for k, v in parse_qs(parts.query).items()}
        path = parts.path.split("/users/me/", 1)[-1]
        self.calls.append(f"{method} {re.sub(r'/[0-9a-f]{6,16}', '/*', path)}")
        if self.failing is not None:
            (status, reason, message), self.failing = self.failing, None
            return _error(status, reason, message)
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return _error(401, "authError", "Request had invalid authentication credentials.")
        if parts.path.startswith("/upload/") and path == "messages/send":
            return _ok(self._send(headers["_raw"], headers["Content-Type"]))
        head, _, rest = path.partition("/")
        if path == "profile":
            return _ok({"emailAddress": ADDRESS.lower(), "historyId": str(self.number)})
        if path == "messages":
            return _ok(self._list(asked))
        if path == "history":
            return self._changes(asked)
        if head == "threads":
            found = [i for i, m in self.messages.items() if m["thread"] == rest]
            return _ok({"id": rest, "messages": [self._shown(i, asked) for i in found]}) if found else _missing()
        id_, _, verb = rest.partition("/")
        if head != "messages" or id_ not in self.messages:
            return _missing()
        if verb == "modify":
            body = json.loads(headers["_body"])
            self.label(id_, add=body.get("addLabelIds") or (), remove=body.get("removeLabelIds") or ())
        return _ok(self._shown(id_, asked))

    def _list(self, asked: dict) -> dict:
        words = " ".join(asked.get("q") or []).split()
        wanted = {w.split(":", 1)[0]: w.split(":", 1)[1] for w in words if not w.startswith("-")}
        without = {w[len("-in:"):].upper().rstrip("S") for w in words if w.startswith("-in:")}
        trash = asked.get("includeSpamTrash") == ["true"]
        found = [
            id_ for id_, m in self.messages.items()
            if m["labels"] >= set(asked.get("labelIds") or [])
            and not {label.rstrip("S") for label in m["labels"]} & without
            and (trash or "TRASH" not in m["labels"])
            and m["at"] >= int(wanted.get("after", 0)) and m["at"] < int(wanted.get("before", 2**40))
            and ("rfc822msgid" not in wanted or _header(m["raw"], "Message-ID").strip("<>") == wanted["rfc822msgid"])
        ]
        found.sort(key=lambda id_: self.messages[id_]["at"], reverse=True)
        start, size = int((asked.get("pageToken") or ["0"])[0]), int((asked.get("maxResults") or ["100"])[0])
        page = [{"id": i, "threadId": self.messages[i]["thread"]} for i in found[start:start + size]]
        return {"messages": page, **({"nextPageToken": str(start + size)} if len(found) > start + size else {})}

    def _changes(self, asked: dict) -> tuple[int, bytes, dict]:
        start = int(asked["startHistoryId"][0])
        if start < self.known_since:
            return _missing()
        # Google's own page says a message here has its id and thread, and not to count on more.
        records = [
            {"id": str(n), kind: [{"message": {"id": i, "threadId": self.messages[i]["thread"]}, **({"labelIds": labels} if labels else {})}]}
            for n, kind, i, labels in self.history if n > start
        ]
        return _ok({"historyId": str(self.number), **({"history": records} if records else {})})

    def _shown(self, id_: str, asked: dict) -> dict:
        m = self.messages[id_]
        shown = {"id": id_, "threadId": m["thread"], "labelIds": sorted(m["labels"]), "internalDate": str(int(m["at"] * 1000))}
        if asked.get("format") == ["raw"]:
            return {**shown, "raw": base64.urlsafe_b64encode(m["raw"]).decode().rstrip("=")}
        names = asked.get("metadataHeaders") or []
        return {**shown, "payload": {"headers": [{"name": n, "value": v} for n in names if (v := _header(m["raw"], n))]}}

    def _send(self, body: bytes, content_type: str) -> dict:
        boundary = content_type.split("boundary=", 1)[1].encode()
        _, about, mail, _ = body.split(b"--" + boundary, 3)
        thread = json.loads(about.split(b"\r\n\r\n", 1)[1]).get("threadId")
        message = BytesParser(policy=policy.default).parsebytes(mail.split(b"\r\n\r\n", 1)[1])
        message.replace_header("Message-ID", f"<CA{uuid.uuid4().hex}@mail.gmail.com>")  # Gmail gives its own
        if not message["To"] or "@" not in message["To"]:
            raise AssertionError("a send names who it is for")
        self.sent.append(message)
        id_ = self.deliver(message.as_bytes(), str(int(thread, 16) if thread else 9000 + self.number), labels=("SENT",))
        return {"id": id_, "threadId": self.messages[id_]["thread"], "labelIds": ["SENT"]}


class ApiDouble:
    """The ``ChannelDouble`` of a Gmail source signed in with Google."""

    provider = "gmail"
    sender = "alice@example.com"

    def __init__(self) -> None:
        self.mailbox, self.lock = Mailbox(), threading.RLock()
        self.config: dict = {"address": ADDRESS}
        self.fields = {"account_key": ADDRESS}
        self._server = None

    def _answer(self, url: str, headers) -> tuple[int, bytes, dict]:
        with self.lock:
            return self.mailbox(url, headers)

    def __enter__(self) -> "ApiDouble":
        self._server = local_http_server(self._answer)
        self.config["base_url"] = self._server.__enter__()
        return self

    def __exit__(self, *exc) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.__exit__(*exc)

    async def credentials(self, _row) -> ResolvedSecrets:
        return ResolvedSecrets(shape=AuthShape.SECRETS, token=SecretStr(TOKEN), identity=ADDRESS)

    def fail_next(self, status: int) -> None:
        with self.lock:
            self.mailbox.failing = (status, "backendError", "Backend Error")

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None, files: Sequence[dict] = ()) -> dict:
        """Mail from ``sender`` received now; ``thread`` is the Message-ID it answers, or a thread number."""
        message = EmailMessage(policy=policy.default)
        message["From"], message["To"], message["Subject"] = sender, ADDRESS.lower(), f"From {sender}"
        message["Date"], message["Message-ID"] = format_datetime(datetime.now(timezone.utc)), make_msgid(domain="example.com")
        if thread and thread.startswith("<"):
            message["In-Reply-To"] = message["References"] = thread
        message.set_content(text)
        with self.lock:
            parent = self.mailbox.named(thread) if thread else None
            number = str(int(self.mailbox.messages[parent]["thread"], 16)) if parent else thread or str(9000 + self.mailbox.number)
            self.mailbox.deliver(message.as_bytes(), number)
        return {"external_id": str(message["Message-ID"]), "thread": number}

    def read(self, external_id: str) -> None:
        with self.lock:
            self.mailbox.label(self.mailbox.named(external_id), remove=["UNREAD"])

    def unread(self, external_id: str) -> bool:
        with self.lock:
            return "UNREAD" in self.mailbox.messages[self.mailbox.named(external_id)]["labels"]

    def sent(self) -> list[dict]:
        with self.lock:
            return [
                {"to": str(m["To"]), "text": m.get_body().get_content().strip(), "thread": str(m["In-Reply-To"] or "") or None, "external_id": str(m["Message-ID"])}
                for m in self.mailbox.sent
            ]


def _header(raw: bytes, name: str) -> str:
    return str(BytesParser(policy=policy.default).parsebytes(raw, headersonly=True).get(name) or "")


def _ok(body: dict) -> tuple[int, bytes, dict]:
    return 200, json.dumps(body).encode(), {"Content-Type": "application/json"}


def _error(status: int, reason: str, message: str) -> tuple[int, bytes, dict]:
    body = {"error": {"code": status, "message": message, "errors": [{"reason": reason, "message": message}]}}
    return status, json.dumps(body).encode(), {"Content-Type": "application/json"}


def _missing() -> tuple[int, bytes, dict]:
    return _error(404, "notFound", "Requested entity was not found.")
