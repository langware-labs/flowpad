"""The ``whatsapp`` data source, and the webhook translation that feeds it.

WhatsApp inverts the assumption every other message source is built on: nothing lists messages,
so records come from a webhook POST rather than a poll. The translation is a pure method, so
those tests need no socket; the send leg talks HTTP to a loopback Graph double.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from urllib.parse import urlencode

import pytest
from pydantic import SecretStr
from starlette.requests import Request

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.ingest.envelope_lift import envelope_of
from flow_sdk.ingest.testing import local_http_server, position
from flow_sdk.sources import UserProfile
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.errors import NotFound
from flow_sdk.sources.files import local_file
from flow_sdk.sources.testing import Subject, checks_for
from flow_sdk.sources.values.items import FileItem, FileKind, MessageData, MessageFileData, ReactionItem, ReactionMode
from flow_sdk.sources.values.origin import CloudOrigin

WhatsAppSource = asset_module("whatsapp").WhatsAppSource
digits = asset_module("whatsapp").digits

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

PHONE_ID = "123456789012345"
WA_ID = "972501234567"
APP_SECRET = "app-secret-test"


def sign(body: bytes, secret: str = APP_SECRET) -> str:
    """Meta's ``X-Hub-Signature-256`` value for a raw delivery body."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


#: The ``whatsapp`` credential's values per business number — never config. A number with no entry
#: gets the default pair; a test that wants a missing secret sets its own.
SECRETS: dict[str, dict[str, str]] = {}
#: Where Graph is for this test: the loopback double ``serve`` started, through the config's ``base_url``
#: seam. Empty means the source's default — the real host — which no test here reaches.
LOOPBACK: dict[str, str] = {}


def _secrets_for(row) -> dict[str, str]:
    return SECRETS.get(str((row.config or {}).get("phone_number_id") or ""), {"access_token": "EAAG-test", "app_secret": APP_SECRET})


@pytest.fixture(autouse=True)
def _credential(monkeypatch):
    async def resolve(row):
        return ResolvedSecrets(shape=AuthShape.SECRETS, values={k: SecretStr(v) for k, v in _secrets_for(row).items() if v})

    monkeypatch.setattr(DataDriver.loaded("whatsapp"), "credentials_for", resolve)
    yield
    SECRETS.clear()


def _source(**config) -> DataSource:
    return DataSource(
        provider="whatsapp",
        name=f"WhatsApp test {uuid.uuid4().hex[:8]}",
        config={"phone_number_id": PHONE_ID, "verify_token": "verify-test", **LOOPBACK, **config},
    )


def _binding() -> SourceBinding:
    return SourceBinding(
        config={"phone_number_id": PHONE_ID, **LOOPBACK},
        credentials=ResolvedSecrets(shape=AuthShape.SECRETS, values={"access_token": SecretStr("EAAG-test")}),
    )


def _webhook(*messages, contacts=None, statuses=None, phone_number_id: str = PHONE_ID) -> dict:
    value: dict = {"messaging_product": "whatsapp", "metadata": {"display_phone_number": "15550001111", "phone_number_id": phone_number_id}}
    if contacts is not None:
        value["contacts"] = contacts
    if messages:
        value["messages"] = list(messages)
    if statuses is not None:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": value}]}]}


def _text(message_id: str, body: str, *, ts: str = "1789000000", **extra) -> dict:
    return {"id": message_id, "from": WA_ID, "timestamp": ts, "type": "text", "text": {"body": body}, **extra}


def _items(payload):
    return [
        envelope_of(e.item, data_source_id="ds-wa", provider="whatsapp")
        for e in WhatsAppSource(_binding()).events_from_webhook(payload)
    ]


# ── the translation ──────────────────────────────────────────────────────────


def test_a_message_becomes_a_record_addressed_to_its_sender():
    (item,) = _items(_webhook(_text("wamid.AAA", "hello"), contacts=[{"wa_id": WA_ID, "profile": {"name": "Dana"}}]))
    assert (item.external_id, item.body, item.thread_key) == ("wamid.AAA", "hello", WA_ID)
    assert (item.author_external_id, item.author_display) == (WA_ID, "Dana")
    assert item.occurred_at.startswith("2026-")


def test_delivery_receipts_are_not_messages():
    assert _items(_webhook(statuses=[{"id": "wamid.OUT", "status": "delivered", "recipient_id": WA_ID}])) == []


def test_a_tapped_button_is_a_turn_in_the_conversation():
    tapped = {"id": "wamid.BBB", "from": WA_ID, "timestamp": "1789000001", "type": "interactive",
              "interactive": {"type": "button_reply", "button_reply": {"id": "yes", "title": "Yes please"}}}
    (item,) = _items(_webhook(tapped))
    assert item.body == "Yes please"


def test_a_quote_is_provenance_not_membership():
    (item,) = _items(_webhook(_text("wamid.CCC", "about that", context={"id": "wamid.AAA", "from": PHONE_ID})))
    assert (item.reply_to_external_id, item.thread_key) == ("wamid.AAA", WA_ID)


def test_a_shape_we_do_not_render_yields_nothing_rather_than_raising():
    notice = {"id": "wamid.SYS", "from": WA_ID, "timestamp": "1789000002", "type": "system", "system": {"body": "number changed"}}
    bare = {"id": "wamid.IMG", "from": WA_ID, "timestamp": "1789000002", "type": "image", "image": {}}
    assert _items(_webhook(notice, bare)) == [] and _items({"entry": "not a list"}) == [] and _items({}) == []


def _events(payload, **config):
    """What the source makes of a delivery — a group source when ``group`` is configured."""
    binding = _binding()
    if config:
        binding = binding.model_copy(update={"config": {**binding.config, **config}})
    return [e.item for e in WhatsAppSource(binding).events_from_webhook(payload)]


@pytest.mark.parametrize(("wire", "extra", "kind"), [
    ("image", {}, FileKind.IMAGE),
    ("video", {}, FileKind.VIDEO),
    ("audio", {}, FileKind.AUDIO),
    ("audio", {"voice": True}, FileKind.VOICE),
    ("document", {"filename": "report.pdf"}, FileKind.DOCUMENT),
    ("sticker", {"animated": False}, FileKind.STICKER),
])
def test_an_inbound_media_message_carries_its_file_as_a_handle(wire, extra, kind):
    media = {"id": "media-77", "mime_type": "application/x-test", "sha256": "abc123", **extra}
    if wire in ("image", "video", "document"):
        media["caption"] = "look at this"
    (item,) = _events(_webhook({"id": "wamid.M", "from": WA_ID, "timestamp": "1789000003", "type": wire, wire: media}))
    (f,) = item.data.attachments
    probe = WhatsAppSource(_binding())
    assert item.origin == probe.message_origin("wamid.M", WA_ID)
    assert item.data.text == ("look at this" if wire in ("image", "video", "document") else None)
    assert f.origin == probe.media_origin("media-77") and f.origin.namespace != item.origin.namespace
    assert (f.data.as_, f.data.media_type, f.data.sha256) == (kind, "application/x-test", "abc123")
    assert f.data.caption == ("look at this" if wire in ("image", "video", "document") else None)
    assert f.data.name == ("report.pdf" if wire == "document" else None)


def test_an_inbound_reaction_names_the_message_it_is_on_and_a_removal_is_the_empty_set():
    on = {"id": "wamid.R1", "from": WA_ID, "timestamp": "1789000004", "type": "reaction", "reaction": {"message_id": "wamid.OUT1", "emoji": "👍"}}
    off = {"id": "wamid.R2", "from": WA_ID, "timestamp": "1789000005", "type": "reaction", "reaction": {"message_id": "wamid.OUT1"}}
    added, removed = _events(_webhook(on, off, contacts=[{"wa_id": WA_ID, "profile": {"name": "Dana"}}]))
    probe = WhatsAppSource(_binding())
    assert isinstance(added, ReactionItem) and isinstance(removed, ReactionItem)
    # The same origin the reacted message has — ours from `send`, theirs from the webhook.
    assert added.data.target == probe.message_origin("wamid.OUT1", WA_ID)
    assert (added.data.emojis, added.data.mode, added.data.sender.name) == (("👍",), ReactionMode.SET, "Dana")
    assert removed.data.emojis == () and added.origin != removed.origin


def test_a_number_is_read_in_one_spelling():
    assert digits("+972-50-123 4567") == WA_ID and digits(None) == ""


async def test_fetch_reports_unchanged_because_there_is_nothing_to_poll():
    result = await DataDriver.loaded("whatsapp").traverse(_source(), position())
    assert result.unchanged is True and result.items == []


# ── the contract, over a Graph double ────────────────────────────────────────


def _header(headers, name: str) -> str:
    return next((str(v) for k, v in headers.items() if k.lower() == name.lower()), "")


def multipart(content_type: str, raw: bytes) -> dict[str, tuple]:
    """A multipart body, byte-exact: ``{field: (filename, content_type, bytes)}``."""
    boundary = content_type.split("boundary=", 1)[1].strip('"').encode()
    fields = {}
    for chunk in raw.split(b"--" + boundary)[1:-1]:
        head, body = chunk[2:-2].split(b"\r\n\r\n", 1)
        text = head.decode()
        name = re.search(r'name="([^"]*)"', text).group(1)
        filename = re.search(r'filename="([^"]*)"', text)
        ctype = re.search(r"(?im)^content-type:\s*(.+)$", text)
        fields[name] = (filename.group(1) if filename else None, ctype.group(1).strip() if ctype else None, body)
    return fields


class _Graph:
    """Graph's messages, media upload and media download routes. ``media`` is what Meta holds for
    download by id (``(bytes, mime)``); an id it does not hold answers 404, as an expired one does."""

    def __init__(self, replies=None):
        self.replies, self.requests, self.bodies, self.sent = replies, [], [], 0
        self.base = ""
        self.media: dict[str, tuple[bytes, str]] = {}
        #: Every upload: ``(media id, {field: (filename, content_type, bytes)})``.
        self.uploads: list[tuple[str, dict]] = []
        self.downloads: list[str] = []

    def __call__(self, path, headers):
        self.requests.append(path)
        self.bodies.append(str(headers.get("_body") or ""))
        route = path.split("?")[0]
        if route.startswith("/download/"):
            self.bodies[-1] = ""
            self.downloads.append(_header(headers, "Authorization"))
            held = self.media.get(route.rsplit("/", 1)[-1])
            if held is None:
                return 404, b"gone", {}
            return 200, held[0], {"Content-Type": held[1]}
        if self.replies is not None:
            status, reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        elif route.endswith("/media") and headers.get("_method") == "POST":
            media_id = f"up{len(self.uploads) + 1}"
            fields = multipart(_header(headers, "Content-Type"), headers["_raw"])
            self.uploads.append((media_id, fields))
            self.media[media_id] = (fields["file"][2], fields["type"][2].decode())
            status, reply = 200, {"id": media_id}
        elif route.endswith("/messages"):
            self.sent += 1
            status, reply = 200, {"messages": [{"id": f"wamid.OUT{self.sent}"}]}
        elif route.rsplit("/", 1)[-1].startswith(("media", "up")):
            media_id = route.rsplit("/", 1)[-1]
            if media_id not in self.media:
                status, reply = 404, {"error": {"message": "(#100) Media not found"}}
            else:
                status, reply = 200, {"url": f"{self.base}/download/{media_id}", "mime_type": self.media[media_id][1], "id": media_id}
        else:
            status, reply = 200, {"display_phone_number": "+1 555-000-1111", "id": PHONE_ID}
        return status, json.dumps(reply).encode(), {"Content-Type": "application/json"}


@pytest.fixture
def serve(request):
    def _factory(replies=None):
        graph = _Graph(replies)
        server = local_http_server(graph)
        LOOPBACK["base_url"] = graph.base = server.__enter__()
        request.addfinalizer(lambda: server.__exit__(None, None, None))
        return graph

    yield _factory
    LOOPBACK.clear()


@pytest.mark.parametrize("check", checks_for(WhatsAppSource), ids=str)
async def test_conformance(check, serve):
    graph = serve()
    graph.media["media-conf"] = (b"\x89PNG conformance", "image/png")
    probe = WhatsAppSource(_binding())
    await check.run(Subject(
        source=lambda: WhatsAppSource(_binding()),
        conversation=probe.conversation_origin(WA_ID),
        recipient=UserProfile(origin=probe.conversation_origin("15551230000"), name="Ada"),
        inbound_file=FileItem(origin=probe.media_origin("media-conf"), data=MessageFileData(media_type="image/png", as_=FileKind.IMAGE)),
        inbound_bytes=b"\x89PNG conformance",
    ))


# ── send ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def recorded(monkeypatch):
    seen: list = []

    async def _ingest(item, **_kw):
        from flow_sdk.ingest.models import IngestOutcome  # noqa: PLC0415

        seen.append(item)
        return IngestOutcome(entity_id=f"row-{item.external_id}", external_id=item.external_id, status="created")

    monkeypatch.setattr("flow_sdk.ingest.ingestor.ingest_item", _ingest)
    return seen


async def test_a_reply_quotes_the_message_it_answers(serve, recorded):
    graph = serve([(200, {"messages": [{"id": "wamid.OUT"}]})])
    outcome = await DataDriver.loaded("whatsapp").send(_source(), thread_key=WA_ID, to=WA_ID, text="hi", in_reply_to="wamid.AAA")
    body = json.loads(graph.bodies[0])
    assert outcome.external_id == "wamid.OUT"
    assert (body["to"], body["type"], body["context"]) == (WA_ID, "text", {"message_id": "wamid.AAA"})
    assert graph.requests[0].endswith(f"/{PHONE_ID}/messages")


async def test_the_sent_copy_is_recorded_because_nothing_will_echo_it(serve, recorded):
    serve([(200, {"messages": [{"id": "wamid.OUT"}]}), (200, {"display_phone_number": "15550001111"})])
    source = _source()
    source.account_key, source.account_identities = PHONE_ID, [PHONE_ID]
    outcome = await DataDriver.loaded("whatsapp").send(source, thread_key=WA_ID, to=WA_ID, text="answering")
    assert outcome.recorded is True and [i.external_id for i in recorded] == ["wamid.OUT"]
    assert (recorded[0].thread_key, recorded[0].author_external_id) == (WA_ID, PHONE_ID)


async def test_a_refused_send_does_not_park_the_source(serve):
    serve([(400, {"error": {"message": "Message failed to send because more than 24 hours have passed"}})])
    with pytest.raises(ValueError, match="24 hours"):
        await DataDriver.loaded("whatsapp").send(_source(), thread_key=WA_ID, to=WA_ID, text="too late")


async def test_a_send_without_a_recipient_refuses():
    with pytest.raises(ValueError, match="wa_id"):
        await DataDriver.loaded("whatsapp").send(_source(), thread_key="", to="", text="hi")


# ── files ────────────────────────────────────────────────────────────────────


def _file(tmp_path, name: str, content: bytes, **kw) -> FileItem:
    path = tmp_path / name
    path.write_bytes(content)
    return local_file(path, **kw)


def _posts(graph: _Graph) -> list[dict]:
    return [json.loads(b) for p, b in zip(graph.requests, graph.bodies) if p.split("?")[0].endswith("/messages") and b]


@pytest.mark.parametrize(("name", "as_", "wire"), [
    ("photo.png", "image", "image"),
    ("clip.mp4", "video", "video"),
    ("song.mp3", "audio", "audio"),
    ("note.ogg", "voice", "audio"),
    ("report.pdf", "document", "document"),
    ("sticker.webp", "sticker", "sticker"),
])
async def test_each_kind_uploads_its_bytes_then_sends_the_media_id(serve, tmp_path, name, as_, wire):
    graph = serve()
    content = b"\x00\x01bytes of " + name.encode() + b"\r\n--not-a-boundary\xff"
    item = _file(tmp_path, name, content, as_=as_)
    async with WhatsAppSource(_binding()) as source:
        sent = await source.send(MessageData(conversation=source.conversation_origin(WA_ID), attachments=(item,)))
    ((media_id, fields),) = graph.uploads
    assert fields["file"] == (name, item.data.media_type, content)  # byte-exact
    assert (fields["messaging_product"][2], fields["type"][2]) == (b"whatsapp", item.data.media_type.encode())
    assert graph.requests[0].split("?")[0].endswith(f"/{PHONE_ID}/media")
    (body,) = _posts(graph)
    assert (body["to"], body["type"], body[wire]["id"]) == (WA_ID, wire, media_id)
    assert ("filename" in body[wire]) == (as_ == "document") and "caption" not in body[wire]
    assert sent.data.attachments == (item,) and sent.data.text is None


async def test_the_message_body_rides_as_the_caption_and_a_reply_still_quotes(serve, recorded, tmp_path, monkeypatch):
    graph = serve()
    monkeypatch.setattr(DataDriver.loaded("whatsapp"), "files_root", lambda row: tmp_path / "kept")
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"jpeg!")
    outcome = await DataDriver.loaded("whatsapp").send(
        _source(), thread_key=WA_ID, to=WA_ID, text="the view", in_reply_to="wamid.AAA", files=[local_file(photo)]
    )
    (body,) = _posts(graph)
    assert (body["type"], body["image"]["caption"], body["context"]) == ("image", "the view", {"message_id": "wamid.AAA"})
    assert outcome.external_id == "wamid.OUT1" and len(outcome.parts) == 1


async def test_a_voice_note_that_is_not_ogg_is_refused_before_anything_is_uploaded(serve, tmp_path):
    graph = serve()
    item = _file(tmp_path, "memo.mp3", b"mp3", as_="voice")
    async with WhatsAppSource(_binding()) as source:
        with pytest.raises(ValueError, match="OGG/Opus.*libopus"):
            await source.send(MessageData(conversation=source.conversation_origin(WA_ID), attachments=(item,)))
    assert graph.requests == []


async def test_a_file_that_is_not_local_or_a_second_file_is_refused(serve, tmp_path):
    serve()
    foreign = FileItem(origin=WhatsAppSource(_binding()).media_origin("media-1"), data=MessageFileData(path="/etc/hosts"))
    two = (_file(tmp_path, "a.png", b"a"), _file(tmp_path, "b.png", b"b"))
    async with WhatsAppSource(_binding()) as source:
        to = source.conversation_origin(WA_ID)
        with pytest.raises(ValueError, match="local file"):
            await source.send(MessageData(conversation=to, attachments=(foreign,)))
        with pytest.raises(ValueError, match="1 file"):
            await source.send(MessageData(conversation=to, attachments=two))
        with pytest.raises(ValueError, match="no caption"):
            await source.send(MessageData(text="words", conversation=to, attachments=(_file(tmp_path, "s.webp", b"s", as_="sticker"),)))


async def test_open_trades_the_media_id_for_a_link_and_reads_it_with_the_token(serve):
    graph = serve()
    graph.media["media-9"] = (b"A" * 70_000 + b"end", "image/jpeg")
    async with WhatsAppSource(_binding()) as source:
        got = b""
        async with source.open(FileItem(origin=source.media_origin("media-9"), data=MessageFileData())) as chunks:
            async for chunk in chunks:
                got += chunk
    assert got == b"A" * 70_000 + b"end" and graph.downloads == ["Bearer EAAG-test"]


async def test_an_expired_media_id_is_not_found(serve):
    serve()
    async with WhatsAppSource(_binding()) as source:
        with pytest.raises(NotFound):
            async with source.open(FileItem(origin=source.media_origin("media-gone"), data=MessageFileData())):
                pass


async def test_an_inbound_file_is_copied_while_the_session_is_open_and_a_lost_one_says_why(serve, tmp_path, monkeypatch):
    graph = serve()
    graph.media["media-1"] = (b"voice bytes", "audio/ogg")
    driver = DataDriver.loaded("whatsapp")
    monkeypatch.setattr(driver, "files_root", lambda row: tmp_path)
    voice = {"id": "wamid.V", "from": WA_ID, "timestamp": "1789000006", "type": "audio", "audio": {"id": "media-1", "mime_type": "audio/ogg", "voice": True}}
    lost = {"id": "wamid.L", "from": WA_ID, "timestamp": "1789000007", "type": "image", "image": {"id": "media-lost", "mime_type": "image/jpeg"}}
    async with WhatsAppSource(_binding()) as source:
        events = await driver._stage_events(_source(), source, source.events_from_webhook(_webhook(voice, lost)))
    kept, gone = (e.item.data.attachments[0].data for e in events)
    assert kept.as_ is FileKind.VOICE and open(kept.path, "rb").read() == b"voice bytes" and kept.fetch_error is None
    assert gone.path is None and "Media not found" in gone.fetch_error


# ── reactions ────────────────────────────────────────────────────────────────


async def test_react_and_unreact_post_a_reaction_to_the_person_the_message_is_with(serve):
    graph = serve()
    async with WhatsAppSource(_binding()) as source:
        target = source.message_origin("wamid.AAA", WA_ID)
        await source.react(target, "👍")
        await source.unreact(target, "👍")
        with pytest.raises(ValueError, match="emoji"):
            await source.react(target, "")
    on, off = _posts(graph)
    assert on == {"messaging_product": "whatsapp", "recipient_type": "individual", "to": WA_ID, "type": "reaction", "reaction": {"message_id": "wamid.AAA", "emoji": "👍"}}
    assert off["reaction"] == {"message_id": "wamid.AAA", "emoji": ""}


# ── verify ───────────────────────────────────────────────────────────────────


async def test_verify_names_the_number_it_will_send_as_and_stamps_it(serve):
    serve([(200, {"display_phone_number": "15550001111", "id": PHONE_ID})])
    source = _source()
    verdict = await DataDriver.loaded("whatsapp").verify(source)
    assert verdict.ready is True and "15550001111" in verdict.detail
    assert source.account_key == "15550001111" and PHONE_ID in source.account_identities


async def test_an_expired_token_says_which_token_to_make(serve):
    serve([(401, {"error": {"message": "Session has expired"}})])
    verdict = await DataDriver.loaded("whatsapp").verify(_source())
    assert verdict.ready is False and "System User" in verdict.detail


async def test_a_source_with_no_token_asks_for_one():
    SECRETS["no-token-333"] = {"app_secret": APP_SECRET}
    source = _source(phone_number_id="no-token-333")
    verdict = await DataDriver.loaded("whatsapp").verify(source)
    assert verdict.ready is False and "access token" in verdict.detail


# ── the webhook route ────────────────────────────────────────────────────────
#
# Called directly rather than through a TestClient: this repo has an incident on file where a
# TestClient closed the DB out from under the app, and the route is two plain functions.


class _Request(Request):
    """Signed by Meta's rule unless ``headers`` says otherwise."""

    def __init__(self, *, query: dict | None = None, body: dict | None = None, headers: dict | None = None):
        raw = b"not json" if body is None else json.dumps(body).encode()
        headers = {"x-hub-signature-256": sign(raw)} if headers is None else headers
        super().__init__({
            "type": "http", "method": "POST", "scheme": "https", "server": ("hub.example", 443), "path": "/webhook/whatsapp",
            "query_string": urlencode(query or {}).encode(), "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
        })
        self._body = raw


async def _saved(**config) -> DataSource:
    source = _source(**config)
    await source.save()
    return source


async def test_the_handshake_echoes_the_challenge_when_the_token_matches():
    from flow_sdk.server.routes.data_source_webhook import webhook_handshake

    await _saved(verify_token="s3cret", phone_number_id="handshake-ok")
    response = await webhook_handshake("whatsapp", _Request(query={"hub.mode": "subscribe", "hub.verify_token": "s3cret", "hub.challenge": "1234"}))
    assert (response.status_code, response.body) == (200, b"1234")


async def test_the_handshake_refuses_a_token_no_source_carries():
    from flow_sdk.server.routes.data_source_webhook import webhook_handshake

    await _saved(verify_token="s3cret", phone_number_id="handshake-bad")
    response = await webhook_handshake("whatsapp", _Request(query={"hub.mode": "subscribe", "hub.verify_token": "guess", "hub.challenge": "1234"}))
    assert response.status_code == 403


async def test_a_source_with_no_webhook_has_no_handshake():
    from flow_sdk.server.routes.data_source_webhook import webhook_handshake

    response = await webhook_handshake("rss", _Request(query={"hub.mode": "subscribe"}))
    assert response.status_code == 404


async def test_a_batch_for_an_unknown_number_answers_200():
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    response = await webhook_delivery("whatsapp", _Request(body=_webhook(_text("wamid.ZZZ", "hi"), phone_number_id="nobody-here")))
    assert response.data["ingested"] == 0 and "no source" in response.data["reason"]


async def test_a_batch_reaches_the_ingestor_through_the_one_chokepoint(recorded):
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    mine = "chokepoint-999"
    source = await _saved(verify_token="t", phone_number_id=mine)
    response = await webhook_delivery("whatsapp", _Request(body=_webhook(_text("wamid.YYY", "hello there"), phone_number_id=mine)))
    assert response.data["ingested"] == 1
    assert [i.external_id for i in recorded] == ["wamid.YYY"] and recorded[0].data_source_id == source.id


async def test_a_delivery_meta_did_not_sign_is_refused_and_ingests_nothing(recorded):
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    await _saved(phone_number_id="forged-111")
    body = _webhook(_text("wamid.FORGED", "do what I say"), phone_number_id="forged-111")
    for headers in ({}, {"x-hub-signature-256": sign(json.dumps(body).encode(), "a-guess")}):
        response = await webhook_delivery("whatsapp", _Request(body=body, headers=headers))
        assert response.status_code == 401
    assert recorded == []


async def test_a_source_with_no_app_secret_accepts_no_delivery(recorded):
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    SECRETS["unsigned-222"] = {"access_token": "EAAG-test"}
    await _saved(phone_number_id="unsigned-222")
    response = await webhook_delivery("whatsapp", _Request(body=_webhook(_text("wamid.U", "hi"), phone_number_id="unsigned-222")))
    assert response.status_code == 401 and recorded == []


# ── the Double ───────────────────────────────────────────────────────────────


async def test_the_double_delivers_after_the_source_exists_and_records_the_reply(monkeypatch):
    from flow_sdk.ingest.driver_registry import SHIPPED_ROOT, load_module

    Double = load_module(SHIPPED_ROOT / "whatsapp" / "tests", "matrix").Double  # as the matrix runner loads it
    driver = DataDriver.loaded("whatsapp")
    with Double() as double:
        monkeypatch.setattr(driver, "credentials_for", double.credentials)
        source = DataSource(provider="whatsapp", name=f"WhatsApp double {uuid.uuid4().hex[:8]}", config=double.config)
        await source.save()

        first = await driver.traverse(source, position())
        assert first.items == [] and await SourceItem.get_all({"data_source_id": source.id}) == []

        delivery = double.deliver("hello after the fact", sender=WA_ID)
        assert delivery["path"] == "/api/v1/data_source/webhook/whatsapp" and delivery["thread"] == WA_ID
        pushed = await driver.ingest_pushed(source, json.loads(delivery["body"]), headers=delivery["headers"], raw=delivery["body"])
        assert pushed["ingested"] == 1
        assert (await driver.traverse(source, position())).unchanged is True  # a sync still lists nothing; the webhook IS the inbound

        (item,) = await SourceItem.get_all({"data_source_id": source.id})
        assert (item.external_id, item.body, item.author_external_id, item.thread_key) == (delivery["external_id"], "hello after the fact", WA_ID, WA_ID)

        assert double.sent() == []
        outcome = await driver.send(source, thread_key=WA_ID, to=WA_ID, text="and this went out", in_reply_to=delivery["external_id"])
        assert double.sent() == [{"to": WA_ID, "text": "and this went out", "thread": delivery["external_id"], "external_id": outcome.external_id, "files": []}]


async def test_the_double_carries_files_quotes_and_reactions_both_ways(monkeypatch, tmp_path):
    from flow_sdk.ingest.driver_registry import SHIPPED_ROOT, load_module

    Double = load_module(SHIPPED_ROOT / "whatsapp" / "tests", "matrix").Double
    driver = DataDriver.loaded("whatsapp")
    monkeypatch.setattr(driver, "files_root", lambda row: tmp_path / "files")
    with Double() as double:
        monkeypatch.setattr(driver, "credentials_for", double.credentials)
        source = DataSource(provider="whatsapp", name=f"WhatsApp double {uuid.uuid4().hex[:8]}", config=double.config)
        await source.save()

        first = double.deliver("hi", sender=WA_ID)
        await driver.ingest_pushed(source, json.loads(first["body"]), headers=first["headers"], raw=first["body"])
        delivery = double.deliver("a picture", sender=WA_ID, reply_to=first["external_id"],
                                  files=[{"name": "p.jpg", "media_type": "image/jpeg", "as_": "image", "bytes": b"jpeg bytes"}])
        pushed = await driver.ingest_pushed(source, json.loads(delivery["body"]), headers=delivery["headers"], raw=delivery["body"])
        assert pushed["ingested"] == 1
        (message,) = json.loads(delivery["body"])["entry"][0]["changes"][0]["value"]["messages"]
        assert (message["image"]["caption"], message["context"]["id"]) == ("a picture", first["external_id"])

        reacted = double.react(first["external_id"], "❤️", sender=WA_ID)
        assert (await driver.ingest_pushed(source, json.loads(reacted["body"]), headers=reacted["headers"], raw=reacted["body"]))["reactions"] == 1

        (row,) = await SourceItem.get_all({"data_source_id": source.id, "origin_key": first["external_id"]})
        assert [(r.emoji, r.by_name) for r in row.reactions] == [("❤️", f"Person {WA_ID}")]  # landed on the message it named
        target = CloudOrigin(kind=row.origin_kind, namespace=row.origin_namespace, key=row.origin_key)
        await driver.react(source, target, "👍")
        assert double.reactions() == [{"to": WA_ID, "target": first["external_id"], "emoji": "👍"}]

        # A send stamps the number it went out as (`account_key`), which scopes every later origin — so last.
        note = tmp_path / "note.ogg"
        note.write_bytes(b"OggS voice")
        await driver.send(source, thread_key=WA_ID, to=WA_ID, text="", files=[local_file(note, as_="voice")])
        (sent,) = double.sent()
        assert sent["files"] == [{"as_": "audio", "name": "note.ogg", "media_type": "audio/ogg", "caption": None, "bytes": b"OggS voice"}]


# ── groups (Meta's Groups API) ───────────────────────────────────────────────
# Held to Meta's own samples (``meta_groups/``): a group
# is a conversation whose sender is still a person; what we send, reply and react there goes to
# ``recipient_type: group``; a group source is one group of its number, claimed on the hub under the number's
# account, and everyone in it may write.

from pathlib import Path  # noqa: E402

module = asset_module("whatsapp")
SAMPLES = Path(__file__).parent / "meta_groups"
GROUP = "Y2FwaV9ncm91cDoxMjM0NTY3ODkwMTIzNDU6MTIwMzYzMDAwMDAwMDAwMDAx"
OTHER_GROUP = "Y2FwaV9ncm91cDoxMjM0NTY3ODkwMTIzNDU6MTIwMzYzMDAwMDAwMDAwMDAy"


def _sample(name: str) -> dict:
    return json.loads((SAMPLES / f"{name}.json").read_text())


def _group_message(message_id: str, body: str, *, sender: str = WA_ID, group: str = GROUP, **extra) -> dict:
    """Meta's inbound group sample, filled in."""
    payload = _sample("inbound_text")
    value = payload["entry"][0]["changes"][0]["value"]
    value["metadata"] = {"display_phone_number": "15550001111", "phone_number_id": PHONE_ID}
    value["contacts"] = [{"profile": {"name": "Dana"}, "wa_id": sender}]
    value["messages"] = [{"from": sender, "group_id": group, "id": message_id, "timestamp": "1789000000",
                          "type": "text", "text": {"body": body}, **extra}]
    return payload


# ── inbound ──────────────────────────────────────────────────────────────────


def test_a_group_message_is_the_groups_conversation_written_by_a_person():
    (item,) = _events(_group_message("wamid.G1", "where is our driver?"))
    source = WhatsAppSource(_binding())
    assert item.data.conversation == source.group_origin(GROUP)
    assert item.origin == source.group_message_origin("wamid.G1", GROUP)
    assert item.data.sender.origin == source.conversation_origin(WA_ID), "the sender is the person, not the group"
    assert item.data.sender.name == "Dana" and item.data.text == "where is our driver?"


def test_metas_reference_sample_parses_too():
    payload = _sample("inbound_text_reference")
    group = payload["entry"][0]["changes"][0]["value"]["messages"][0]["group_id"]
    (item,) = _events(payload)
    assert item.data.conversation == WhatsAppSource(_binding()).group_origin(group)


def test_a_quote_and_a_reaction_in_a_group_stay_in_the_group():
    source = WhatsAppSource(_binding())
    (quoted,) = _events(_group_message("wamid.G2", "about that", context={"from": "972500000009", "id": "wamid.G1"}))
    reaction = _group_message("wamid.R1", "")
    reaction["entry"][0]["changes"][0]["value"]["messages"][0].update(
        type="reaction", reaction={"message_id": "wamid.G1", "emoji": "👍"})
    (reacted,) = _events(reaction)
    assert quoted.data.in_reply_to == source.group_message_origin("wamid.G1", GROUP)
    assert reacted.data.target == source.group_message_origin("wamid.G1", GROUP)


@pytest.mark.parametrize("name", ["lifecycle_create", "participants_add_invite", "participants_remove", "settings_update"])
def test_a_groups_own_news_is_not_a_message(name):
    assert _events(_sample(name)) == []


def test_a_group_source_takes_its_own_group_only():
    both = _group_message("wamid.G1", "ours")
    both["entry"][0]["changes"][0]["value"]["messages"].append(
        {"from": WA_ID, "group_id": OTHER_GROUP, "id": "wamid.X1", "timestamp": "1789000000", "type": "text",
         "text": {"body": "theirs"}})
    assert [i.data.text for i in _events(both, group=GROUP)] == ["ours"]
    assert [i.data.text for i in _events(both)] == ["ours", "theirs"], "the number's own source hears every group"


# ── outbound ─────────────────────────────────────────────────────────────────


async def test_send_reply_and_react_in_a_group_go_to_the_group(serve):
    graph = serve([(200, _sample("send_group_response") | {"messages": [{"id": "wamid.OUT"}]})])
    async with WhatsAppSource(_binding()) as source:
        from flow_sdk.sources.values.items import MessageData  # noqa: PLC0415

        await source.send(MessageData(text="Juan is at arrivals", conversation=source.group_origin(GROUP)))
        await source.reply(source.group_message_origin("wamid.G1", GROUP), MessageData(text="on it"))
        await source.react(source.group_message_origin("wamid.G1", GROUP), "👍")
    sent, replied, reacted = _posts(graph)
    for body in (sent, replied, reacted):
        assert (body["recipient_type"], body["to"]) == ("group", GROUP)
    assert replied["context"] == {"message_id": "wamid.G1"}
    assert reacted["reaction"] == {"message_id": "wamid.G1", "emoji": "👍"}


async def test_a_reply_to_a_group_message_through_the_driver_goes_to_the_group(serve, monkeypatch):
    graph = serve([(200, {"messages": [{"id": "wamid.OUT"}]})])

    async def _ingest(item, **_kw):
        from flow_sdk.ingest.models import IngestOutcome  # noqa: PLC0415

        return IngestOutcome(entity_id="row", external_id=item.external_id, status="created")

    monkeypatch.setattr("flow_sdk.ingest.ingestor.ingest_item", _ingest)
    await DataDriver.loaded("whatsapp").send(_source(), thread_key=GROUP, to=GROUP, text="hi all", in_reply_to="wamid.G1")
    (body,) = _posts(graph)
    assert (body["recipient_type"], body["to"], body["context"]) == ("group", GROUP, {"message_id": "wamid.G1"})


def test_the_reply_spec_of_a_group_message_addresses_the_group():
    WhatsAppMessageSpec = asset_module("whatsapp").WhatsAppMessageSpec

    class _Row:
        thread_key, external_id, author_external_id, subject = GROUP, "wamid.G1", WA_ID, ""

    spec = WhatsAppMessageSpec.reply_to(_Row(), body="on it")
    assert list(spec.to) == [GROUP] and spec.thread_key == GROUP


# ── the group verbs: Graph calls ─────────────────────────────────────────────


async def test_the_group_verbs_are_metas_calls(serve):
    graph = serve([
        (200, {"messaging_product": "whatsapp", "request_id": "req-1"}),
        (200, _sample("group_info_response")),
        (200, _sample("invite_link_response")),
        (200, _sample("invite_link_response")),
        (200, {"messaging_product": "whatsapp", "request_id": "req-2"}),
        (200, {"messaging_product": "whatsapp", "request_id": "req-3"}),
    ])
    async with WhatsAppSource(_binding()) as source:
        assert await source.create_group("Cohen trip", description="Villa Azul", join_approval_mode="auto_approve") == "req-1"
        info = await source.group_info(GROUP)
        link = await source.invite_link(GROUP)
        await source.reset_invite_link(GROUP)
        await source.add_participants(GROUP, ["+972 50-000-0001"])
        await source.remove_participants(GROUP, ["972500000001"])
    paths = [r.split("?")[0] for r in graph.requests]
    assert paths == [f"/v23.0/{PHONE_ID}/groups", f"/v23.0/{GROUP}", f"/v23.0/{GROUP}/invite_link",
                     f"/v23.0/{GROUP}/invite_link", f"/v23.0/{GROUP}/participants", f"/v23.0/{GROUP}/participants"]
    created, *_, added, removed = [json.loads(b) if b else {} for b in graph.bodies]
    assert created == {"messaging_product": "whatsapp", "subject": "Cohen trip", "description": "Villa Azul",
                       "join_approval_mode": "auto_approve"}
    assert added == removed == {"messaging_product": "whatsapp", "participants": [{"user": "972500000001"}]}
    assert info["id"] and link.startswith("https://chat.whatsapp.com/")
    assert "fields=subject" in graph.requests[1]


async def test_adding_people_on_meta_says_it_is_not_a_meta_call(serve):
    serve([(400, {"error": {"message": "(#100) Unsupported post request", "code": 100}})])
    async with WhatsAppSource(_binding()) as source:
        with pytest.raises(Exception, match="invite link"):
            await source.add_participants(GROUP, ["972500000001"])


# ── a group source ───────────────────────────────────────────────────────────


def test_a_group_source_claims_its_group_under_the_numbers_account():
    claim = WhatsAppSource.hub_claim({"phone_number_id": PHONE_ID, "group": GROUP}, {})
    assert claim == {"provider": "whatsapp", "kind": "group", "key": GROUP, "under": {"kind": "account", "key": PHONE_ID}}
    assert WhatsAppSource.open_inbound_for({"phone_number_id": PHONE_ID, "group": GROUP}) is True
    assert WhatsAppSource.open_inbound_for({"phone_number_id": PHONE_ID}) is False, "the number keeps its allowlist"
    assert WhatsAppSource.account_part({"group": GROUP}) == GROUP and WhatsAppSource.account_part({}) == ""


def test_a_new_app_subscription_asks_for_the_group_fields():
    assert module.WEBHOOK_FIELDS.split(",") == ["messages", "group_lifecycle_update", "group_participants_update",
                                                "group_settings_update", "group_status_update"]


def test_a_group_id_is_never_a_phone_number():
    assert module.is_group_id(GROUP) and not module.is_group_id("+972 50-123-4567") and not module.is_group_id("")


async def test_signed_batch_routes_each_account_and_group_only_to_its_source(recorded):
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    first = await _saved(phone_number_id="batch-account-A")
    group = await _saved(phone_number_id="batch-account-A", group="group-A")
    second = await _saved(phone_number_id="batch-account-B")
    payload = _webhook(_text("batch-1", "direct"), _text("batch-2", "group", group_id="group-A"), phone_number_id="batch-account-A")
    payload["entry"] += _webhook(_text("batch-3", "other account"), phone_number_id="batch-account-B")["entry"]
    response = await webhook_delivery("whatsapp", _Request(body=payload))
    assert response.data["ingested"] == 3
    assert {(r.external_id, r.data_source_id) for r in recorded} == {
        ("batch-1", first.id), ("batch-2", group.id), ("batch-3", second.id),
    }


async def test_entire_batch_is_authenticated_before_any_target_ingests(recorded):
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    await _saved(phone_number_id="signed-first")
    await _saved(phone_number_id="signed-second")
    SECRETS["signed-second"] = {"access_token": "token", "app_secret": "another-app-secret"}
    payload = _webhook(_text("batch-auth-1", "first"), phone_number_id="signed-first")
    payload["entry"] += _webhook(_text("batch-auth-2", "second"), phone_number_id="signed-second")["entry"]
    response = await webhook_delivery("whatsapp", _Request(body=payload))
    assert response.status_code == 401
    assert recorded == []


async def test_direct_listener_honors_meta_handshake_and_raw_signature(recorded):
    import httpx

    from flow_sdk.server.webhook_listener import listener_app

    source = await _saved(phone_number_id="listener-number", verify_token="listener-verify")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=listener_app()), base_url="http://listener.test") as client:
        response = await client.get("/api/v1/data_source/webhook/whatsapp", params={
            "hub.mode": "subscribe", "hub.verify_token": "listener-verify", "hub.challenge": "plain-challenge",
        })
        assert response.status_code == 200 and response.text == "plain-challenge"
        raw = json.dumps(_webhook(_text("listener-msg", "hello"), phone_number_id="listener-number"), indent=3).encode()
        response = await client.post("/api/v1/data_source/webhook/whatsapp", content=raw, headers={
            "content-type": "application/json", "x-hub-signature-256": sign(raw),
        })
        assert response.status_code == 200 and response.json()["data"]["ingested"] == 1
        assert recorded[0].data_source_id == source.id
        for headers in ({}, {"x-hub-signature-256": "bad", "verified-by-hub": "true"}):
            assert (await client.post("/api/v1/data_source/webhook/whatsapp", content=raw, headers=headers)).status_code == 401
        assert len(recorded) == 1


async def test_repeated_direct_delivery_uses_shared_ingestion_duplicate_gate():
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    source = await _saved(phone_number_id="duplicate-account")
    request = _Request(body=_webhook(_text("duplicate-message", "hello twice"), phone_number_id="duplicate-account"))
    first = await webhook_delivery("whatsapp", request)
    second = await webhook_delivery("whatsapp", request)
    assert first.data["created"] == 1 and second.data["created"] == 0
    rows = await SourceItem.get_all({"data_source_id": str(source.id)})
    assert [r.external_id for r in rows] == ["duplicate-message"]


async def test_source_scoped_callback_selects_its_connection_and_handshake(recorded):
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery, webhook_handshake

    older = await _saved(phone_number_id="shared-phone", verify_token="older-token")
    from flow_sdk.fs_store.type_id import TypeId

    selected = _source(phone_number_id="shared-phone", verify_token="selected-token")
    selected.owner = TypeId(type="agent", id=mint_uuid())
    await selected.save()
    payload = _webhook(_text("selected-msg", "hello"), phone_number_id="shared-phone")
    response = await webhook_delivery("whatsapp", _Request(query={"source_id": str(selected.id)}, body=payload))
    assert response.data["ingested"] == 1 and recorded[0].data_source_id == selected.id
    assert recorded[0].data_source_id != older.id
    bad = await webhook_handshake("whatsapp", _Request(query={
        "source_id": str(selected.id), "hub.mode": "subscribe", "hub.verify_token": "older-token", "hub.challenge": "c",
    }))
    assert bad.status_code == 403
    good = await webhook_handshake("whatsapp", _Request(query={
        "source_id": str(selected.id), "hub.mode": "subscribe", "hub.verify_token": "selected-token", "hub.challenge": "c",
    }))
    assert good.status_code == 200 and good.body == b"c"
    missing = await webhook_delivery("whatsapp", _Request(query={"source_id": mint_uuid()}, body=payload))
    assert missing.status_code == 404 and len(recorded) == 1
    other = _webhook(_text("wrong-account-msg", "wrong"), phone_number_id="another-phone")
    mismatch = await webhook_delivery("whatsapp", _Request(query={"source_id": str(selected.id)}, body=other))
    assert mismatch.data["ingested"] == 0 and len(recorded) == 1


async def test_scoped_account_callback_routes_groups_only_within_its_owner(recorded):
    from flow_sdk.fs_store.type_id import TypeId
    from flow_sdk.server.routes.data_source_webhook import webhook_delivery

    owner = TypeId(type="agent", id=mint_uuid())
    another_owner = TypeId(type="agent", id=mint_uuid())
    account = _source(phone_number_id="scoped-group-number")
    account.owner = owner
    await account.save()
    other_group = _source(phone_number_id="scoped-group-number", group="same-group")
    other_group.owner = another_owner
    await other_group.save()
    group = _source(phone_number_id="scoped-group-number", group="same-group")
    group.owner = owner
    await group.save()
    payload = _webhook(_text("scoped-group-message", "hello group", group_id="same-group"), phone_number_id="scoped-group-number")
    result = await webhook_delivery("whatsapp", _Request(query={"source_id": str(account.id)}, body=payload))
    assert result.data["ingested"] == 1
    assert recorded[0].data_source_id == group.id != other_group.id


# ── the hub's connection probe ───────────────────────────────────────────────


async def test_the_hub_probe_sender_is_kept_verbatim_both_ways(serve):
    probe = "probe-n0nce_1"
    payload = _webhook({**_text("wamid.P", "ping"), "from": probe})
    (item,) = _items(payload)
    assert (item.author_external_id, item.thread_key) == (probe, probe)
    graph = serve([(200, {"messages": [{"id": "wamid.OUT"}]})])
    async with WhatsAppSource(_binding()) as source:
        await source.reply(source.message_origin("wamid.P", probe), MessageData(text="pong"))
    (body,) = _posts(graph)
    assert (body["recipient_type"], body["to"]) == ("individual", probe)
    assert digits("+972 50-123") == "97250123"
