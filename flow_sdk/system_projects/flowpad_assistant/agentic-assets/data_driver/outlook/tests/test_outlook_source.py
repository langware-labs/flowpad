"""The ``outlook`` data source, against a real socket serving Microsoft Graph's mail shapes: the
inbox's delta feed, Message-ID as identity, draft → send, and replies through ``createReply``."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote

import pytest
from pydantic import SecretStr

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.ingest.sync import sync_source
from flow_sdk.ingest.testing import make_data_source
from flow_sdk.sources import UserProfile
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.errors import InvalidCursor
from flow_sdk.sources.testing import Subject, checks_for
from flow_sdk.sources.testing.http import local_http_server
from flow_sdk.sources.values.items import MessageData
from flow_sdk.stream_inbox.projection import project_source_item
from tests.unit._detached_tasks import drain_detached

outlook = asset_module("outlook")
OutlookSource = outlook.OutlookSource

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

ME = "me@outlook.test"


def _message(n: int, *, read: bool = False, conversation: str = "C1", attachments: bool = False) -> dict:
    return {
        "id": f"G{n}", "internetMessageId": f"<m{n}@x.test>", "conversationId": conversation,
        "subject": f"subject {n}", "receivedDateTime": f"2026-11-0{n}T10:00:00Z", "isRead": read,
        "hasAttachments": attachments, "body": {"contentType": "text", "content": f"body {n}"},
        "from": {"emailAddress": {"name": "Robin Kline", "address": "robin@x.test"}},
        "toRecipients": [{"emailAddress": {"name": "Me", "address": ME}}], "ccRecipients": [],
        "webLink": f"https://outlook.live.com/owa/?ItemID=G{n}",
    }


class _FakeGraph:
    """A mailbox: the inbox's delta feed pages by ``$skip``, drafts send, and every call is recorded."""

    def __init__(self):
        self.inbox = [_message(n) for n in (1, 2, 3)]
        #: Where mail that leaves the inbox goes; each folder's change feed answers what arrived since.
        self.folders: dict[str, list[dict]] = {"deleteditems": [], "archive": []}
        self.drafts: dict[str, dict] = {}
        self.sent: list[dict] = []
        self.patched: list[tuple[str, dict]] = []
        self.calls: list[tuple[str, str]] = []
        self.prefers: list[str] = []
        self.next_id = 100
        self.expired = False

    def move(self, n: int, folder: str) -> None:
        """What deleting (``deleteditems``) or archiving (``archive``) message ``n`` in Outlook does."""
        message = next(m for m in self.inbox if m["id"] == f"G{n}")
        self.inbox.remove(message)
        self.folders[folder].append(message)

    def __call__(self, path, headers):
        method = headers.get("_method", "GET")
        route, _, query = unquote(path).partition("?")
        params = {k: v[0] for k, v in parse_qs(query).items()}
        body = json.loads(headers["_body"]) if headers.get("_body") else {}
        self.calls.append((method, unquote(path)))
        self.prefers.append(str(headers.get("Prefer") or ""))
        parts = route.strip("/").split("/")
        if parts == ["me"]:
            return _ok({"id": "U1", "mail": ME, "userPrincipalName": ME, "displayName": "Me"})
        if parts[:4] == ["me", "mailFolders", "inbox", "messages"]:
            if len(parts) == 5:
                return self._delta(params, headers)
            if "$filter" in params and " lt " in params["$filter"]:
                bound = params["$filter"].split(" lt ")[1]
                older = sorted((m for m in self.inbox if m["receivedDateTime"] < bound), key=lambda m: m["receivedDateTime"], reverse=True)
                return _ok({"value": older[: int(params.get("$top") or 50)]})
            return _ok({"value": self.inbox[:1]})
        if parts[:2] == ["me", "mailFolders"] and len(parts) == 5 and parts[2] in self.folders:
            held = self.folders[parts[2]]
            start = int(str(params.get("$deltatoken") or "T0")[1:])
            # Where this fake is served: a double on its own port says so (``base``), never Microsoft's host.
            feed = f"{getattr(self, 'base', '') or outlook.GRAPH_API_BASE}/me/mailFolders/{parts[2]}/messages/delta"
            return _ok({"value": [{"id": m["id"], "internetMessageId": m["internetMessageId"]} for m in held[start:]], "@odata.deltaLink": f"{feed}?$deltatoken=T{len(held)}"})
        if parts == ["me", "messages"] and method == "POST":
            return _ok(self._draft(body))
        if parts == ["me", "messages"]:
            wanted = params.get("$filter", "")
            if wanted.startswith("internetMessageId eq "):
                key = wanted.split("eq ", 1)[1].strip("'").replace("''", "'")
                return _ok({"value": [m for m in self.inbox + self.sent if m["internetMessageId"] == key]})
            if wanted.startswith("conversationId eq "):
                key = wanted.split("eq ", 1)[1].strip("'")
                return _ok({"value": [m for m in self.inbox + self.sent if m["conversationId"] == key]})
        if parts[:2] == ["me", "messages"] and len(parts) >= 3:
            graph_id, rest = parts[2], parts[3:]
            if rest == ["createReply"]:
                answered = next(m for m in self.inbox + self.sent if m["id"] == graph_id)
                return _ok(self._draft({"subject": f"Re: {answered['subject']}", **body.get("message", {})}, conversation=answered["conversationId"]))
            if rest == ["send"]:
                self.sent.append({"receivedDateTime": "2026-11-09T10:00:00Z", **self.drafts.pop(graph_id)})
                return 202, b"", {}
            if rest == ["attachments"]:
                return _ok({"value": [{"id": "A1", "name": "a.txt", "contentType": "text/plain", "size": 5}]})
            if rest == ["attachments", "A1"]:
                return _ok({"id": "A1", "contentBytes": base64.b64encode(b"hello").decode()})
            if method == "PATCH":
                self.patched.append((graph_id, body))
                if graph_id in self.drafts:
                    self.drafts[graph_id].update(body)
                    return _ok(self.drafts[graph_id])
                return _ok({})
        return 404, json.dumps({"error": {"message": "NotFound"}}).encode(), {}

    def _delta(self, params, headers):
        if self.expired:
            return 410, json.dumps({"error": {"code": "SyncStateNotFound", "message": "gone"}}).encode(), {}
        prefer = str(headers.get("Prefer") or "")
        size = int(prefer.rsplit("maxpagesize=", 1)[1]) if "maxpagesize=" in prefer else 50
        skip = int(params.get("$skip") or 0)
        page = self.inbox[skip:skip + size]
        base = f"{outlook.GRAPH_API_BASE}/me/mailFolders/inbox/messages/delta"
        link = {"@odata.nextLink": f"{base}?$skip={skip + size}"} if skip + size < len(self.inbox) else {"@odata.deltaLink": f"{base}?$deltatoken=T{len(self.inbox)}"}
        return _ok({"value": page, **link})

    def _draft(self, body, conversation="C9"):
        self.next_id += 1
        draft = {"id": f"D{self.next_id}", "internetMessageId": f"<sent{self.next_id}@x.test>", "conversationId": conversation, **body}
        self.drafts[draft["id"]] = draft
        return draft


def _token(value):
    async def resolve(_row):
        return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr(value))

    return resolve


def _ok(payload):
    return 200, json.dumps(payload).encode(), {"Content-Type": "application/json"}


@pytest.fixture
def graph(monkeypatch):
    fake = _FakeGraph()
    with local_http_server(fake) as base:
        monkeypatch.setattr(outlook, "GRAPH_API_BASE", base)
        yield fake


def _source(**config) -> OutlookSource:
    return OutlookSource(SourceBinding(
        config={"address": ME, **config}, credentials=ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr("t")),
    ))


@pytest.mark.parametrize("check", checks_for(OutlookSource), ids=str)
async def test_conformance(check, graph):
    probe = _source()
    await check.run(Subject(
        source=_source,
        seeded=tuple(probe.origin(f"<m{n}@x.test>") for n in (1, 2, 3)),
        conversation=probe.thread_origin("C1"),
        recipient=UserProfile(origin=probe.origin("ada@x.test"), name="Ada", address="ada@x.test"),
    ))


async def test_a_message_is_named_by_its_message_id_and_carries_its_conversation(graph):
    async with _source() as source:
        page = await source.fetch()
    first = page.items[0]
    assert first.origin.key == "<m1@x.test>" and first.data.conversation == source.thread_origin("C1")
    assert first.data.sender.address == "robin@x.test" and first.data.text == "body 1" and first.data.read is False
    assert first.data.raw["graph_id"] == "G1"


async def test_bodies_are_asked_for_as_text(graph):
    async with _source() as source:
        await source.fetch()
    delta = next(i for i, (_, path) in enumerate(graph.calls) if "/delta" in path)
    assert 'outlook.body-content-type="text"' in graph.prefers[delta]


async def test_the_delta_link_is_where_the_next_pass_resumes(graph):
    async with _source() as source:
        first = await source.fetch(page_size=2)
        assert first.next_cursor and first.resume_cursor == first.next_cursor
        last = await source.fetch(first.next_cursor, page_size=2)
    assert last.next_cursor is None and last.resume_cursor.startswith("delta:") and "deltatoken" in last.resume_cursor


async def test_an_expired_sync_is_an_invalid_cursor(graph):
    async with _source() as source:
        resume = (await source.fetch()).resume_cursor
        graph.expired = True
        with pytest.raises(InvalidCursor):
            await source.fetch(resume)


async def test_a_new_mail_is_a_draft_sent_and_named_by_its_message_id(graph):
    async with _source() as source:
        sent = await source.send(MessageData(text="hi", recipients=(UserProfile(origin=source.origin("ada@x.test"), address="ada@x.test"),)))
    assert graph.sent[0]["toRecipients"] == [{"emailAddress": {"address": "ada@x.test"}}]
    assert sent.origin.key == graph.sent[0]["internetMessageId"] and sent.data.conversation == source.thread_origin("C9")


async def test_a_reply_answers_the_message_its_message_id_names(graph):
    async with _source() as source:
        sent = await source.reply(source.origin("<m2@x.test>"), MessageData(text="thanks"))
    assert graph.sent[0]["subject"] == "Re: subject 2" and graph.sent[0]["body"]["content"] == "thanks"
    assert sent.data.conversation == source.thread_origin("C1") and sent.data.in_reply_to == source.origin("<m2@x.test>")


async def test_a_send_into_a_conversation_replies_to_its_newest_message(graph):
    async with _source() as source:
        await source.send(MessageData(text="more", conversation=source.thread_origin("C1")))
    assert ("POST", "/me/messages/G3/createReply") in graph.calls  # the newest of C1


async def test_an_attachment_is_listed_and_opened(graph):
    graph.inbox = [_message(1, attachments=True)]
    async with _source() as source:
        item = (await source.fetch()).items[0]
        file = item.data.attachments[0]
        async with source.open(file) as chunks:
            assert b"".join([c async for c in chunks]) == b"hello"
    assert file.data.name == "a.txt"


async def test_reading_in_flowpad_reaches_outlook_only_when_asked(graph):
    async with _source(mark_read_in_outlook=True) as source:
        await source.mark_read(source.origin("<m1@x.test>"), True)
    assert graph.patched == [("G1", {"isRead": True})]


async def test_verify_names_the_account_actually_connected(graph):
    async with _source(address="someone.else@x.test") as source:
        verdict = await source.verify()
    assert not verdict.ready and ME in verdict.detail
    async with _source() as source:
        assert (await source.verify()).ready


async def test_a_backward_read_is_older_and_newest_first(graph):
    async with _source() as source:
        page = await source.fetch(narrow={"before": datetime(2026, 11, 3, tzinfo=timezone.utc)})
    assert [i.origin.key for i in page.items] == ["<m2@x.test>", "<m1@x.test>"]


async def test_mail_deleted_or_archived_in_outlook_leaves_the_inbox_here(graph, monkeypatch):
    graph.inbox = [_message(n, conversation=f"C{n}") for n in (1, 2, 3)]
    monkeypatch.setattr(DataDriver.loaded("outlook"), "credentials_for", _token("t"))
    source = make_data_source("outlook", config={"address": ME})
    await source.save()
    # Its delta link names this test's server: a source left behind would be adopted, link and all, by the next
    # test that connects the same mailbox.
    try:
        now = datetime(2026, 11, 5, tzinfo=timezone.utc)
        await sync_source(source, now=now)
        # The projector is an event subscriber of the running app; a test places what was read itself.
        for item in await SourceItem.get_all({"data_source_id": str(source.id)}):
            await project_source_item(item, source=source, notify=False, announce=False)

        graph.move(1, "deleteditems")
        graph.move(2, "archive")
        report = await sync_source(await DataSource.get_one({"id": source.id}), now=now)
        await drain_detached()  # the stream inbox recounts in a task of its own

        held = {item.external_id: item for item in await SourceItem.get_all({"data_source_id": str(source.id)})}
        assert report.removed == 1 and sorted(held) == ["<m2@x.test>", "<m3@x.test>"]
        archived = {}
        for key, item in held.items():
            message = await FlowMessage.get_one({"source_item_id": str(item.id)})
            archived[key] = (await Conversation.get_one({"id": str(message.conversation_id)})).is_archived()
        assert archived == {"<m2@x.test>": True, "<m3@x.test>": False}
    finally:
        await source.delete()
