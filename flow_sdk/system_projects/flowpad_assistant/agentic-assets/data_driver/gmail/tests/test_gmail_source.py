"""The ``gmail`` data source over a fake IMAP + SMTP mailbox: mapping, the UID cursor, outbound
MIME, reply routing and the targeted reply lookup — with the way in (a Google sign-in's token, or an app
password) reaching the source only as the ``gmail`` credential."""
from __future__ import annotations

import base64
import imaplib
import json
import os
import smtplib
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.ingest.driver_registry import asset_module, load_module
from flow_sdk.ingest.health import SourceHealth, classify
from flow_sdk.ingest.sync import sync_source
from flow_sdk.ingest.testing import make_data_source, position
from flow_sdk.sources import UserProfile
from flow_sdk.stream_inbox.projection import project_source_item
from tests.unit._detached_tasks import drain_detached
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.errors import NotFound
from flow_sdk.sources.files import local_file
from flow_sdk.sources.testing import Subject, checks_for
from flow_sdk.sources.values.items import FileKind, MessageData

GmailSource = asset_module("gmail").GmailSource
smtp_message = asset_module("gmail").smtp_message
gmail_source = asset_module("gmail")

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

ADDRESS = "Captain@Gmail.com"
PASSWORD = "app-pass"
ALL_MAIL = "[Gmail]/All Mail"
#: Not "Trash": Gmail names its folders in the account's language, and only the flag says which is which.
TRASH = "[Gmail]/Bin"


def _raw(*, message_id="<incoming@gmail.test>", in_reply_to="<question@gmail.test>", sender="Sailor <sailor@example.com>",
         to="captain@gmail.com", subject="Treasure", text="The treasure is under the mast.", files=(),
         date="Tue, 2 Sep 2025 12:00:00 +0000") -> bytes:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message["Date"] = date
    if message_id:
        message["Message-ID"] = message_id
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
    message.set_content(text)
    for name, media_type, blob in files:
        maintype, _, subtype = media_type.partition("/")
        message.add_attachment(blob, maintype=maintype, subtype=subtype, filename=name)
    return message.as_bytes()


MAP = ("map.png", "image/png", b"\x89PNG\r\n\x1a\n" + bytes(range(256)))
LOG = ("log.pdf", "application/pdf", b"%PDF-1.4 the captain's log")


class _Gmail:
    """INBOX and All Mail over IMAP; SMTP files what it sends into All Mail only, the way Gmail does."""

    def __init__(self, validity="44"):
        self.validity, self.boxes, self.next_uid, self.sent, self.calls = validity, {"INBOX": [], ALL_MAIL: [], TRASH: []}, 1, [], []
        #: The UIDs read (``\\Seen``), the mailbox's change counter (0: no CONDSTORE) and when each UID last changed.
        self.seen, self.modseq, self.changed = set(), 0, {}

    def flag(self, uid: int, seen: bool) -> None:
        """What reading (or unreading) a message in Gmail does to the mailbox."""
        (self.seen.add if seen else self.seen.discard)(uid)
        self.modseq += 1
        self.changed[uid] = self.modseq

    def archive(self, uid: int, back: bool = False) -> None:
        """What archiving a message in Gmail does (``back``: moving it to the inbox again): it stays in
        All Mail, its inbox label goes, and the change counter moves."""
        entry = next(e for e in self.boxes[ALL_MAIL] if e[0] == uid)
        self.boxes["INBOX"] = [e for e in self.boxes["INBOX"] if e[0] != uid] + ([entry] if back else [])
        self.modseq += 1
        self.changed[uid] = self.modseq

    def trash(self, uid: int) -> None:
        """What deleting a message in Gmail does: its one copy moves to Trash, under that folder's next UID."""
        entry = next(e for e in self.boxes[ALL_MAIL] if e[0] == uid)
        for box in ("INBOX", ALL_MAIL):
            self.boxes[box] = [e for e in self.boxes[box] if e[0] != uid]
        self.boxes[TRASH].append((len(self.boxes[TRASH]) + 1, *entry[1:]))
        self.modseq += 1

    def deliver(self, raw: bytes, thread: str, *, uid=None, sent=False) -> int:
        uid = uid or self.next_uid
        self.next_uid = max(self.next_uid, uid) + 1
        self.boxes[ALL_MAIL].append((uid, thread, raw))
        if not sent:
            self.boxes["INBOX"].append((uid, thread, raw))
        return uid

    def imap(self, _host, _port=None):
        return _Imap(self)

    def smtp(self, _host, _port=None):
        return _Smtp(self)


def _sent(raw: bytes) -> datetime:
    return parsedate_to_datetime(BytesParser().parsebytes(raw, headersonly=True)["Date"])


class _Imap:
    def __init__(self, gmail):
        self.g, self.box = gmail, None

    def login(self, _address, password):
        if password != PASSWORD:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")
        return "OK", []

    def select(self, box, readonly=True):
        # Gmail's own parser: a mailbox name with a space must arrive quoted.
        if " " in box and not (box.startswith('"') and box.endswith('"')):
            return "BAD", [b"Could not parse command"]
        self.box, self.readonly = box.strip('"'), readonly
        return "OK", []

    def response(self, name):
        if name == "HIGHESTMODSEQ":
            return name, [str(self.g.modseq).encode()] if self.g.modseq else [None]
        return name, [b"9" if self.box == TRASH else self.g.validity.encode()]

    def list(self):
        flags = {"INBOX": "", ALL_MAIL: " \\All", TRASH: " \\Trash"}
        return "OK", [f'(\\HasNoChildren{flag}) "/" "{name}"'.encode() for name, flag in flags.items()]

    def uid(self, command, *args):
        self.g.calls.append((command, *args))
        entries = sorted(self.g.boxes[self.box])
        if command == "SEARCH":
            criteria = args[1:]
            if criteria[0] == "ALL" or criteria[0] == "SINCE":
                uids = [e[0] for e in entries]
            elif criteria[0].startswith("UID "):
                low = int(criteria[0][4:].split(":")[0])
                uids = [e[0] for e in entries if e[0] >= low] or ([entries[-1][0]] if entries else [])
            elif criteria[0] == "BEFORE":
                # IMAP's BEFORE: a whole day, on the message's date, never a time of day.
                day = datetime.strptime(criteria[1], "%d-%b-%Y").date()
                uids = [e[0] for e in entries if _sent(e[2]).date() < day]
            elif criteria[0] == "X-GM-THRID":
                uids = [e[0] for e in entries if e[1] == criteria[1]]
            else:
                uids = [e[0] for e in entries if f"Message-ID: {criteria[2]}".encode() in e[2]]
            return "OK", [" ".join(map(str, uids)).encode()]
        if command == "STORE":
            if self.readonly:
                return "NO", [b"mailbox selected read-only"]
            self.g.flag(int(args[0]), args[1] == "+FLAGS")
            return "OK", []
        query = args[1]
        wanted = {e[0] for e in entries} if args[0] == "1:*" else {int(u) for u in args[0].split(",")}
        if "CHANGEDSINCE" in query:
            since = int(query.rsplit("CHANGEDSINCE", 1)[1].strip(" )"))
            wanted = {uid for uid in wanted if self.g.changed.get(uid, 0) > since}
        parts = []
        for uid, thread, raw in entries:
            if uid in wanted:
                if not self.readonly and ("RFC822" in query or "BODY[" in query):  # IMAP: fetching a body reads it
                    self.g.flag(uid, True)
                body = raw if "RFC822" in query else raw.split(b"\n\n", 1)[0] + b"\r\n\r\n"
                labels = '("\\\\Inbox")' if uid in {e[0] for e in self.g.boxes["INBOX"]} else "()"
                named = f" X-GM-LABELS {labels}" if "X-GM-LABELS" in query else ""
                parts.append((f"{uid} (UID {uid} X-GM-THRID {thread}{named} BODY {{{len(body)}}}".encode(), body))
                # After the literal, the way a server may answer: the flags close the response.
                parts.append((b" FLAGS (\\Seen))" if uid in self.g.seen else b" FLAGS ())") if "FLAGS" in query else b")")
        return "OK", parts

    def logout(self):
        return "BYE", []


class _Smtp:
    def __init__(self, gmail):
        self.g = gmail

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def login(self, _address, password):
        if password != PASSWORD:
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    def send_message(self, message):
        parent = str(message.get("In-Reply-To") or "")
        thread = next((t for _, t, r in self.g.boxes[ALL_MAIL] if parent and f"Message-ID: {parent}".encode() in r), None)
        self.g.sent.append(message)
        self.g.deliver(message.as_bytes(), thread or str(9000 + self.g.next_uid), sent=True)


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    """The ``gmail`` credential, resolved — read here from the ``GMAIL_*`` variables a test sets. A test with a
    double patches over it."""

    async def resolve(_row):
        values = {k: SecretStr(v) for k in ("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD") if (v := os.environ.get(k))}
        return ResolvedSecrets(shape=AuthShape.SECRETS, values=values)

    monkeypatch.delenv("GMAIL_ADDRESS", raising=False)
    monkeypatch.setattr(DataDriver.loaded("gmail"), "credentials_for", resolve)


@pytest.fixture
def gmail(monkeypatch):
    fake = _Gmail()
    monkeypatch.setattr(gmail_source, "IMAP_TLS", fake.imap)
    monkeypatch.setattr(gmail_source, "SMTP_TLS", fake.smtp)
    monkeypatch.setenv("GMAIL_APP_PASSWORD", PASSWORD)
    return fake


def _row(**config):
    return SimpleNamespace(id="gmail-source", provider="gmail", account_key="", account_identities=[], config={"address": ADDRESS, **config})


def _view(prior=None, *, cursor=None, window_start=None):
    return position(prior, cursor=cursor, window_start=window_start)


@pytest.fixture
def black_hole():
    """A server that accepts a connection and never says a word."""
    import socket

    server = socket.create_server(("127.0.0.1", 0))
    yield server
    server.close()


def _silent_binding(server):
    port = server.getsockname()[1]
    return SourceBinding(
        config={"address": ADDRESS, "imap_host": f"imap://127.0.0.1:{port}"},
        credentials=ResolvedSecrets(shape=AuthShape.ENV, values={"GMAIL_APP_PASSWORD": SecretStr(PASSWORD)}),
    )


@pytest.mark.parametrize("check", checks_for(GmailSource), ids=str)
async def test_conformance(check, gmail, black_hole):
    for n in (1, 2, 3):
        gmail.deliver(_raw(message_id=f"<m{n}@x>", in_reply_to="", date=f"Tue, {n} Sep 2025 12:00:00 +0000"), "9988")
    gmail.deliver(_raw(message_id="<files@x>", in_reply_to="", files=(LOG, MAP)), "9989", sent=True)
    probe = GmailSource(_binding())
    await check.run(Subject(
        source=lambda: GmailSource(_binding()),
        seeded=tuple(probe.origin(f"<m{n}@x>") for n in (1, 2, 3)),
        conversation=probe.thread_origin("9988"),
        recipient=UserProfile(origin=probe.origin("sailor@example.com"), address="sailor@example.com"),
        # Handed out by an earlier session: `open` finds the message again in All Mail.
        inbound_file=_attachment(probe, "<files@x>", 1),
        inbound_bytes=MAP[2],
        silent=lambda: GmailSource(_silent_binding(black_hole)),
    ))


def _binding():
    return SourceBinding(config={"address": ADDRESS}, credentials=ResolvedSecrets(shape=AuthShape.ENV, values={"GMAIL_APP_PASSWORD": SecretStr(PASSWORD)}))


def _attachment(source, message_key, index):
    from flow_sdk.sources.values.items import FileItem, MessageFileData

    return FileItem(origin=source.origin(f"{message_key}#{index}"), data=MessageFileData())


async def _read(source, file) -> bytes:
    async with source.open(file) as chunks:
        return b"".join([chunk async for chunk in chunks])


def test_gmail_is_a_registered_message_source_read_with_the_gmail_credential():
    manifest = json.loads(
        (Path(__file__).parents[1] / "data_driver.json").read_text()
    )
    driver = DataDriver.loaded("gmail")
    assert (driver.kind, driver.sends, driver.identity_config_key) == ("datasource.api.gmail", True, "address")
    assert manifest["dependencies"]["gmail"]["credential"] == "gmail" and "app_password" not in manifest["config"]
    assert driver.has_setup  # a new source owes Setup: its verify logs in


async def test_verify_holds_with_an_app_password(gmail):
    source = await DataDriver.loaded("gmail").open(_row())
    async with source:
        verdict = await source.verify()
    assert verdict.ready and ADDRESS in verdict.detail


async def test_verify_owes_setup_without_an_app_password_and_says_googles_refusal(gmail, monkeypatch):
    monkeypatch.delenv("GMAIL_APP_PASSWORD")
    source = await DataDriver.loaded("gmail").open(_row())
    async with source:
        verdict = await source.verify()
    assert not verdict.ready and verdict.detail == "Add an app password"

    monkeypatch.setenv("GMAIL_APP_PASSWORD", "wrong")
    source = await DataDriver.loaded("gmail").open(_row())
    async with source:
        verdict = await source.verify()
    assert not verdict.ready and verdict.refused and "Invalid credentials" in verdict.detail


async def test_the_password_is_a_credential_with_googles_display_spacing_dropped(monkeypatch):
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    source = await DataDriver.loaded("gmail").open(_row())
    assert source._password() == "abcdefghijklmnop" and "GMAIL_APP_PASSWORD" not in source.config


async def test_the_address_falls_back_to_the_environment(monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", "env@gmail.com")
    source = await DataDriver.loaded("gmail").open(_row(address=""))
    assert source.address == "env@gmail.com"


async def test_an_imap_message_maps_and_advances_the_uid_cursor(gmail):
    gmail.deliver(_raw(), "9988", uid=7)
    result = await DataDriver.loaded("gmail").traverse(_row(), _view(cursor=GmailSource.resume_at("44", 6)))
    (item,) = result.items
    assert (item.external_id, item.thread_key, item.reply_to_external_id) == ("<incoming@gmail.test>", "captain@gmail.com:9988", "<question@gmail.test>")
    assert (item.author_external_id, item.body.strip()) == ("sailor@example.com", "The treasure is under the mast.")
    assert ("SEARCH", None, "UID 7:*") in gmail.calls
    assert result.cursor == GmailSource.resume_at("44", 7)


async def test_changed_uid_validity_resets_the_cursor_and_supplies_stable_identity(gmail):
    gmail.validity = "45"
    gmail.deliver(_raw(message_id=""), "7", uid=1)
    result = await DataDriver.loaded("gmail").traverse(_row(), _view(cursor=GmailSource.resume_at("44", 900)))
    assert result.items[0].external_id == "imap:45:1" and result.cursor == GmailSource.resume_at("45", 1)


async def test_a_refused_login_needs_a_person(gmail, monkeypatch):
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "wrong")
    with pytest.raises(Exception) as caught:
        await DataDriver.loaded("gmail").traverse(_row(), _view())
    assert classify(caught.value)[0] is SourceHealth.CONFIG_ERROR


def test_smtp_message_has_cross_transport_reply_headers():
    message = smtp_message(sender="captain@gmail.com", recipient="agent@example.com", subject="Re: Treasure", text="Arr, found it.", in_reply_to="<incoming@agent.test>")
    assert str(message["Message-ID"]).endswith("@gmail.com>")
    assert (message["In-Reply-To"], message["References"]) == ("<incoming@agent.test>", "<incoming@agent.test>")
    assert message.get_content().strip() == "Arr, found it."


def test_imap_page_is_fetched_in_one_round_trip():
    class Client:
        calls = []

        def uid(self, *args):
            self.calls.append(args)
            return "OK", [(b"1 (UID 8 X-GM-THRID 22 RFC822 {1}", b"a"), (b"2 (UID 9 X-GM-THRID 23 RFC822 {1}", b"b")]

    client = Client()
    messages = gmail_source._fetch_messages(client, [8, 9])
    assert client.calls == [("FETCH", "8,9", "(UID X-GM-THRID FLAGS RFC822)")]
    assert [(m.uid, m.thread_id) for m in messages] == [(8, "22"), (9, "23")]


async def test_a_reply_routes_to_the_author_with_the_reply_headers(gmail):
    gmail.deliver(_raw(), "9988")
    out = await DataDriver.loaded("gmail").send(_row(), thread_key="", to="sailor@example.com", text="Arr.", in_reply_to="<incoming@gmail.test>")
    (sent,) = gmail.sent
    assert (sent["To"], sent["In-Reply-To"], sent["Subject"]) == ("sailor@example.com", "<incoming@gmail.test>", "Re: Treasure")
    assert out.external_id == str(sent["Message-ID"]) and out.recorded is True


async def test_a_reply_copies_the_people_it_is_told_to_and_never_the_author_or_us(gmail):
    gmail.deliver(_raw(), "9988")
    await DataDriver.loaded("gmail").send(
        _row(), thread_key="", to="sailor@example.com", text="Arr.", in_reply_to="<incoming@gmail.test>",
        cc="mate@example.com, Sailor@example.com, mate@example.com",
    )
    (sent,) = gmail.sent
    assert (sent["To"], sent["Cc"]) == ("sailor@example.com", "mate@example.com")


async def test_reply_lookup_fetches_only_the_newest_matching_header(monkeypatch):
    class Client:
        calls = []

        def login(self, address, password):
            return "OK", []

        def select(self, mailbox, readonly):
            return "OK", []

        def response(self, name):
            return "UIDVALIDITY", [b"44"]

        def uid(self, *args):
            self.calls.append(args)
            if args[0] == "SEARCH":
                return "OK", [b"7 8"]
            if "HEADER.FIELDS" in args[2]:
                return "OK", [
                    (b"1 (UID 7 X-GM-THRID 21 BODY {1}", b"In-Reply-To: <other@example.com>\r\n\r\n"),
                    (b"2 (UID 8 X-GM-THRID 22 BODY {1}", b"In-Reply-To: <sent@example.com>\r\n\r\n"),
                ]
            return "OK", [(b"2 (UID 8 X-GM-THRID 22 RFC822 {1}", b"a")]

        def logout(self):
            return "BYE", []

    client = Client()
    monkeypatch.setattr(gmail_source, "IMAP_TLS", lambda host, port: client)
    snapshot = gmail_source.find_reply_inbox(gmail_source.Mailbox("captain@gmail.com", "password"), "<sent@example.com>")
    assert snapshot.uid_validity == "44" and [m.uid for m in snapshot.messages] == [8]
    assert client.calls == [
        ("SEARCH", None, "ALL"),
        ("FETCH", "7,8", "(UID X-GM-THRID BODY.PEEK[HEADER.FIELDS (IN-REPLY-TO)])"),
        ("FETCH", "8", "(UID X-GM-THRID FLAGS RFC822)"),
    ]


async def test_reply_wait_reuses_the_targeted_lookup(monkeypatch):
    clients = iter((object(), object()))
    opens, closes = [], []
    searches = [(), (gmail_source.FetchedMessage(8, "22", _raw()),)]

    def open_inbox(account, mailbox="INBOX"):
        opens.append((account.address, account.password))
        return next(clients), "44"

    monkeypatch.setenv("GMAIL_APP_PASSWORD", "password")
    monkeypatch.setattr(gmail_source, "open_inbox", open_inbox)
    monkeypatch.setattr(gmail_source, "_find_reply_messages", lambda active, external_id: searches.pop(0))
    monkeypatch.setattr(gmail_source, "close_inbox", lambda active: closes.append(active))

    reply = await DataDriver.loaded("gmail").wait_for_reply(_row(), "<question@gmail.test>")

    assert reply.external_id == "<incoming@gmail.test>"
    assert opens == [(ADDRESS, "password"), (ADDRESS, "password")] and len(closes) == 2


async def test_an_expected_reply_is_stored_under_the_origin_it_returns(monkeypatch):
    """``expect_reply`` ingests the reply it found, and the returned envelope names the row.

    Gmail scopes every origin under its mailbox (``<account>/INBOX``), so the identity is the one
    the source stamped — ``reply.origin`` — not one re-derived from the row's account alone
    (``envelope_lift.origin_of`` gives ``<account>``, which no Gmail row is stored under)."""
    import uuid

    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.builtin.source_item import SourceItem
    from flow_sdk.ingest.driver_runtime import SendOutcome

    monkeypatch.setenv("GMAIL_APP_PASSWORD", "password")
    monkeypatch.setattr(gmail_source, "open_inbox", lambda account, mailbox="INBOX": (object(), "44"))
    monkeypatch.setattr(gmail_source, "close_inbox", lambda active: None)
    monkeypatch.setattr(gmail_source, "_find_reply_messages", lambda active, external_id: (gmail_source.FetchedMessage(8, "22", _raw()),))
    driver = await DataDriver.get("gmail")
    address = ADDRESS.lower()
    source = driver.create_source(driver.create_config(address=address), name=f"gmail-{uuid.uuid4().hex[:8]}",
                                  account_key=address, account_identities=[address])
    await source.save()

    reply = await source.expect_reply(SendOutcome(external_id="<question@gmail.test>"))

    assert reply.origin is not None and reply.origin.namespace == f"{address}/INBOX"
    stored = await SourceItem.find_existing(str(source.id), reply.origin)
    assert stored is not None and stored.external_id == "<incoming@gmail.test>"


async def test_the_double_delivers_after_the_source_exists_and_records_the_reply(monkeypatch):
    Double = load_module(Path(__file__).parent, "matrix").Double  # as the matrix runner loads it
    driver = DataDriver.loaded("gmail")
    with Double() as double:
        monkeypatch.setattr(driver, "credentials_for", double.credentials)
        row = _row(**double.config)
        first = await driver.traverse(row, _view())
        assert not first.items

        delivered = double.deliver("Where is the treasure?", sender="sailor@example.com")
        second = await driver.traverse(row, _view(cursor=first.cursor))
        (item,) = second.items
        assert (item.external_id, item.author_external_id, item.body.strip()) == (delivered["external_id"], "sailor@example.com", "Where is the treasure?")
        assert item.thread_key == f"captain@gmail.com:{delivered['thread']}"

        out = await driver.send(row, thread_key="", to="sailor@example.com", text="Under the mast.", in_reply_to=delivered["external_id"])
        (sent,) = double.sent()
        assert sent == {"to": "sailor@example.com", "text": "Under the mast.", "thread": delivered["external_id"], "external_id": out.external_id}


async def test_inbound_attachments_map_in_order_and_open_from_the_session(gmail):
    gmail.deliver(_raw(files=(LOG, MAP)), "9988", uid=7)
    async with GmailSource(_binding()) as source:
        (item,) = (await source.fetch()).items
        log, chart = item.data.attachments
        assert [(f.origin.key, f.data.name, f.data.media_type, f.data.size, f.data.as_) for f in (log, chart)] == [
            ("<incoming@gmail.test>#0", "log.pdf", "application/pdf", len(LOG[2]), FileKind.DOCUMENT),
            ("<incoming@gmail.test>#1", "map.png", "image/png", len(MAP[2]), FileKind.IMAGE),
        ]
        assert chart.origin.namespace == item.origin.namespace and item.data.text.strip() == "The treasure is under the mast."
        assert item.data.sender.name == "Sailor"  # the sender's name, never an attachment's file name
        fetches = len(gmail.calls)
        assert (await _read(source, chart), await _read(source, log)) == (MAP[2], LOG[2])
        assert len(gmail.calls) == fetches  # served from this session's copy, no round trip


async def test_an_attachment_of_mail_without_a_message_id_reopens_by_its_uid(gmail):
    gmail.deliver(_raw(message_id="", files=(MAP,)), "9988", uid=3)
    async with GmailSource(_binding()) as source:
        assert await _read(source, _attachment(source, "imap:44:3", 0)) == MAP[2]
        with pytest.raises(Exception, match="no attachment 4"):
            await _read(source, _attachment(source, "imap:44:3", 4))


async def test_files_go_out_as_mime_attachments_on_the_threaded_reply(gmail, tmp_path):
    gmail.deliver(_raw(), "9988")
    paths = []
    for name, _media_type, blob in (LOG, MAP):
        (path := tmp_path / name).write_bytes(blob)
        paths.append(local_file(path))
    out = await DataDriver.loaded("gmail").send(
        _row(), thread_key="", to="sailor@example.com", text="The log and the map.", in_reply_to="<incoming@gmail.test>", files=tuple(paths)
    )
    (sent,) = gmail.sent  # one email carries the body and every file
    assert (sent["In-Reply-To"], sent["References"], sent["Subject"]) == ("<incoming@gmail.test>", "<incoming@gmail.test>", "Re: Treasure")
    assert gmail_source.message_body(sent).strip() == "The log and the map."
    assert gmail_source.message_attachments(sent) == [LOG, MAP]
    assert out.parts == (str(sent["Message-ID"]),)


async def test_a_file_without_text_sends_an_empty_body(gmail, tmp_path):
    (path := tmp_path / "map.png").write_bytes(MAP[2])
    async with GmailSource(_binding()) as source:
        recipient = UserProfile(origin=source.origin("sailor@example.com"), address="sailor@example.com")
        sent = await source.send(MessageData(recipients=(recipient,), attachments=(local_file(path),)))
    (mail,) = gmail.sent
    assert gmail_source.message_attachments(mail) == [MAP] and not gmail_source.message_body(mail).strip()
    assert sent.data.text is None and [f.data.name for f in sent.data.attachments] == ["map.png"]


async def test_a_file_that_is_not_local_is_refused_before_any_io(gmail):
    async with GmailSource(_binding()) as source:
        recipient = UserProfile(origin=source.origin("sailor@example.com"), address="sailor@example.com")
        with pytest.raises(ValueError, match="local file"):
            await source.send(MessageData(text="hi", recipients=(recipient,), attachments=(_attachment(source, "<m@x>", 0),)))
    assert not gmail.sent and not gmail.calls


async def test_the_double_carries_files_both_ways(monkeypatch, tmp_path):
    Double = load_module(Path(__file__).parent, "matrix").Double
    driver = DataDriver.loaded("gmail")
    with Double() as double:
        monkeypatch.setattr(driver, "credentials_for", double.credentials)
        delivered = double.deliver("The map.", sender="sailor@example.com", files=[{"name": MAP[0], "media_type": MAP[1], "bytes": MAP[2]}])
        async with await driver.open(_row(**double.config)) as source:
            (item,) = (await source.fetch()).items
            (chart,) = item.data.attachments
            assert chart.origin.key == f"{delivered['external_id']}#0" and await _read(source, chart) == MAP[2]
        (path := tmp_path / LOG[0]).write_bytes(LOG[2])
        await driver.send(_row(**double.config), thread_key="", to="sailor@example.com", text="The log.", in_reply_to=delivered["external_id"], files=(local_file(path),))
        (sent,) = double.sent()
        assert sent["thread"] == delivered["external_id"] and sent["files"] == [{"name": LOG[0], "media_type": LOG[1], "bytes": LOG[2]}]


# ── reading backwards ────────────────────────────────────────────────────────
def _dated(gmail, stamps):
    """One INBOX message per stamp (in delivery order), each its own Message-ID."""
    for n, stamp in enumerate(stamps):
        gmail.deliver(_raw(message_id=f"<b{n}@x>", in_reply_to="", date=stamp), "77")


async def test_a_backward_read_is_one_page_of_older_mail_newest_first(gmail):
    _dated(gmail, [
        "Mon, 1 Sep 2025 08:00:00 +0000", "Tue, 2 Sep 2025 08:00:00 +0000", "Tue, 2 Sep 2025 11:00:00 +0000",
        "Tue, 2 Sep 2025 12:00:00 +0000",  # the bound itself: not older
        "Tue, 2 Sep 2025 15:00:00 +0000", "Wed, 3 Sep 2025 09:00:00 +0000",
    ])
    bound = datetime(2025, 9, 2, 12, tzinfo=timezone.utc)
    async with GmailSource(_binding()) as source:
        page = await source.fetch(None, page_size=2, narrow={"before": bound})
    assert ("SEARCH", None, "BEFORE", "03-Sep-2025") in gmail.calls
    assert [item.data.sent_at for item in page.items] == [
        datetime(2025, 9, 2, 11, tzinfo=timezone.utc), datetime(2025, 9, 2, 8, tzinfo=timezone.utc)]
    assert page.next_cursor is None and page.resume_cursor is None


async def test_a_backward_read_ignores_the_since_window_and_older_beyond_a_page(gmail):
    _dated(gmail, [f"{d} Aug 2025 10:00:00 +0000" for d in ("Fri, 1", "Sat, 2", "Sun, 3")])
    async with GmailSource(_binding()) as source:
        page = await source.fetch(None, page_size=10, narrow={"before": datetime(2025, 9, 2, tzinfo=timezone.utc)})
    assert [item.origin.key for item in page.items] == ["<b2@x>", "<b1@x>", "<b0@x>"]


async def test_the_forward_read_is_unchanged_by_backward_paging(gmail):
    _dated(gmail, ["Mon, 1 Sep 2025 08:00:00 +0000", "Tue, 2 Sep 2025 08:00:00 +0000"])
    async with GmailSource(_binding()) as source:
        page = await source.fetch(GmailSource.resume_at("44", 1))
    assert [call for call in gmail.calls if call[0] == "SEARCH"] == [("SEARCH", None, "UID 2:*")]
    assert [item.origin.key for item in page.items] == ["<b1@x>"]
    assert page.resume_cursor == GmailSource.resume_at("44", 2)


async def test_mail_in_a_charset_python_does_not_know_still_syncs(gmail):
    # Hebrew mail often declares iso-8859-8-i, which Python has no codec for.
    hebrew = (b"From: Dana <dana@example.com>\r\nTo: captain@gmail.com\r\n"
              b"Subject: =?iso-8859-8-i?B?" + base64.b64encode("שלום - בדיקה".encode("iso-8859-8")) + b"?=\r\n"
              b"Message-ID: <hebrew@gmail.test>\r\nDate: Tue, 2 Sep 2025 12:00:00 +0000\r\n"
              b'Content-Type: text/plain; charset="iso-8859-8-i"\r\nContent-Transfer-Encoding: 8bit\r\n\r\n'
              + "שלום".encode("iso-8859-8"))
    gmail.deliver(_raw(), "1", uid=7)
    gmail.deliver(hebrew, "2", uid=8)
    result = await DataDriver.loaded("gmail").traverse(_row(), _view(cursor=GmailSource.resume_at("44", 6)))
    assert sorted(item.body.strip() for item in result.items) == ["The treasure is under the mast.", "שלום"]
    assert "שלום - בדיקה" in [item.name for item in result.items]


# ── read state ──────────────────────────────────────────────────────────────


async def test_mail_arrives_as_read_as_gmail_has_it_and_a_later_change_is_a_report(gmail):
    gmail.deliver(_raw(message_id="<read@x>"), "1", uid=7)
    gmail.deliver(_raw(message_id="<unread@x>"), "2", uid=8)
    gmail.flag(7, True)
    driver = DataDriver.loaded("gmail")

    # A cursor written before flags were followed: the counter is recorded, nothing is backfilled.
    first = await driver.traverse(_row(), _view(cursor=GmailSource.resume_at("44", 6)))
    assert {item.external_id: item.data.read for item in first.items} == {"<read@x>": True, "<unread@x>": False}
    assert first.reads == [] and first.cursor == GmailSource.resume_at("44", 8, 1, "9.0")

    gmail.flag(8, True)  # read in Gmail
    second = await driver.traverse(_row(), _view(cursor=first.cursor))
    assert second.items == [] and second.cursor == GmailSource.resume_at("44", 8, 2, "9.0")
    assert [(r.data.target.key, r.data.read) for r in second.reads] == [("<unread@x>", True)]

    # Nothing changed since: the mailbox is not asked for flags at all.
    gmail.calls.clear()
    third = await driver.traverse(_row(), _view(cursor=second.cursor))
    assert third.reads == [] and not [c for c in gmail.calls if c[0] == "FETCH"]


async def test_a_read_made_here_is_stored_in_gmail_only_when_the_source_says_so(gmail):
    uid = gmail.deliver(_raw(message_id="<mark@x>"), "1")
    driver, target = DataDriver.loaded("gmail"), GmailSource(_binding()).origin("<mark@x>")

    assert await driver.mark_read(_row(), target, True) is False
    assert uid not in gmail.seen and not [c for c in gmail.calls if c[0] == "STORE"]

    row = _row(mark_read_in_gmail=True)
    assert await driver.mark_read(row, target, True) is True and uid in gmail.seen
    assert await driver.mark_read(row, target, False) is True and uid not in gmail.seen
    with pytest.raises(NotFound):
        await driver.mark_read(row, GmailSource(_binding()).origin("<gone@x>"), True)


# ── calendar invites ────────────────────────────────────────────────────────

INVITE_ICS = (
    "BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:voyage-1@example.com\r\nSEQUENCE:2\r\n"
    "ORGANIZER;CN=Chair:mailto:chair@example.com\r\nDTSTART:20261203T050000Z\r\nDTEND:20261203T053000Z\r\n"
    "SUMMARY:Voyage planning\r\nATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:captain@gmail.com\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
)


def _invite_raw() -> bytes:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "Chair <chair@example.com>", "captain@gmail.com", "Invitation: Voyage planning"
    message["Message-ID"], message["Date"] = "<invite@gmail.test>", "Tue, 2 Sep 2025 12:00:00 +0000"
    message.set_content("You are invited.")
    message.add_alternative(INVITE_ICS, subtype="calendar", params={"method": "REQUEST"})
    return message.as_bytes()


@pytest.mark.parametrize(
    ("verdict", "named"),
    [
        ("mx.google.com; spf=fail smtp.mailfrom=evil.example; dkim=none; dmarc=pass header.from=example.com", True),
        ("mx.google.com; dkim=pass header.i=@example.com; spf=softfail smtp.mailfrom=list.example", True),
        ("mx.google.com; spf=pass smtp.mailfrom=sailor@example.com", True),
        ("mx.google.com; spf=fail smtp.mailfrom=evil.example; dkim=none; dmarc=fail header.from=example.com", False),
        ("mx.google.com; spf=pass smtp.mailfrom=example.com; dkim=pass header.i=@example.com; dmarc=fail header.from=example.com", False),
        ("mx.google.com; spf=pass smtp.mailfrom=evil.example; dkim=pass header.i=@notexample.com", False),
        ("mx.google.com; spf=pass smtp.mailfrom=example.com.evil.example", False),
    ],
)
def test_mail_names_its_sender_only_when_the_receiving_server_vouches_for_it(verdict, named):
    """``From`` is typed by the writer: mail the server found forged is nobody's on an allowlist or a contact
    card (pentest 1228-PI-8). Only the server's own header counts, the first one; one the mail brought is below."""
    mail = BytesParser().parsebytes(_raw())
    mail["Authentication-Results"] = "mx.google.com; dmarc=pass header.from=example.com"  # brought by the mail
    raw = f"Authentication-Results: {verdict}\r\n".encode() + mail.as_bytes()
    item = GmailSource(_binding())._item("44", gmail_source.FetchedMessage(7, "9988", raw))
    assert (item.data.sender is not None) is named
    assert item.data.raw["from"] == "Sailor <sailor@example.com>"  # what it claimed is kept either way
    if named:
        assert item.data.item_author_id == "sailor@example.com"


# ── mail that leaves the inbox in Gmail ─────────────────────────────────────

READ_AT = datetime(2025, 9, 3, 12, 0, tzinfo=timezone.utc)


async def _read_into_the_inbox(gmail, *message_ids) -> DataSource:
    """A Gmail source that has read ``message_ids`` (UIDs 1, 2, ...) into the stream inbox."""
    for thread, message_id in enumerate(message_ids, start=1):
        gmail.deliver(_raw(message_id=message_id, in_reply_to=""), str(thread))
    gmail.flag(len(message_ids), False)  # Gmail counts changes
    # Its own mailbox: mail is named within its mailbox, and the tests share one database.
    source = make_data_source("gmail", config={"address": f"{uuid.uuid4().hex[:8]}@gmail.com"})
    await source.save()
    await sync_source(source, now=READ_AT)
    # The projector is an event subscriber of the running app; a test places what was read itself.
    for item in await SourceItem.get_all({"data_source_id": str(source.id)}):
        await project_source_item(item, source=source, notify=False, announce=False)
    return source


async def _read_again(source):
    report = await sync_source(await DataSource.get_one({"id": source.id}), now=READ_AT)
    await drain_detached()  # the stream inbox recounts in a task of its own
    return report


async def _conversation_of(source, message_id) -> Conversation:
    (item,) = await SourceItem.get_all({"data_source_id": str(source.id), "external_id": message_id})
    message = await FlowMessage.get_one({"source_item_id": str(item.id)})
    return await Conversation.get_one({"id": str(message.conversation_id)})


async def _held(source) -> list[str]:
    return sorted(item.external_id for item in await SourceItem.get_all({"data_source_id": str(source.id)}) or [])


async def test_mail_deleted_in_gmail_leaves_the_stream_inbox(gmail):
    source = await _read_into_the_inbox(gmail, "<Gone@x>", "<stays@x>")
    gone = await _conversation_of(source, "<Gone@x>")

    gmail.trash(1)
    gmail.trash(gmail.deliver(_raw(message_id="<never-read@x>"), "3"))  # deleted before it was ever read here
    report = await _read_again(source)

    assert report.removed == 1 and await _held(source) == ["<stays@x>"]
    assert await Conversation.get_one({"id": gone.id}) is None
    # Nothing changed since: the mailbox is asked for the new mail, and nothing else.
    gmail.calls.clear()
    await _read_again(source)
    assert [call[0] for call in gmail.calls] == ["SEARCH"]


async def test_a_source_read_before_deleted_mail_was_followed_drops_what_is_in_trash(gmail):
    source = await _read_into_the_inbox(gmail, "<Gone@x>", "<stays@x>")
    gmail.trash(1)
    row = await DataSource.get_one({"id": source.id})
    row.cursor = GmailSource.resume_at("44", 2, gmail.modseq)  # as written before this was followed
    await row.save_runtime()

    assert (await _read_again(source)).removed == 1 and await _held(source) == ["<stays@x>"]


async def test_mail_archived_in_gmail_is_archived_here_and_an_archive_made_here_stays(gmail):
    source = await _read_into_the_inbox(gmail, "<put-away@x>", "<kept@x>")

    gmail.archive(1)
    await _read_again(source)
    assert (await _conversation_of(source, "<put-away@x>")).is_archived()

    gmail.archive(1, back=True)
    await _read_again(source)
    assert not (await _conversation_of(source, "<put-away@x>")).is_archived()

    # Archived here, then only read in Gmail: its labels did not change, so it stays archived here.
    kept = await _conversation_of(source, "<kept@x>")
    await kept.set_archived(datetime.now(timezone.utc))
    gmail.flag(2, True)
    await _read_again(source)
    assert (await _conversation_of(source, "<kept@x>")).is_archived() and await _held(source) == ["<kept@x>", "<put-away@x>"]


def test_an_inline_invite_is_kept_as_a_calendar_file():
    message = BytesParser(policy=gmail_source.policy.default).parsebytes(_invite_raw())
    assert [(name, media) for name, media, _ in gmail_source.message_attachments(message)] == [("invite.ics", "text/calendar")]


async def test_answering_an_invite_mails_its_organizer_an_itip_reply(gmail):
    from flow_sdk.sources.calendar import parse_invite, reply_ics

    gmail.deliver(_invite_raw(), "77")
    invite = parse_invite(INVITE_ICS.encode())
    target = GmailSource(_binding()).origin("<invite@gmail.test>")
    await DataDriver.loaded("gmail").answer_invite(
        _row(), target, reply_ics(invite, "captain@gmail.com", "accepted"), "Accepted: Voyage planning", invite.organizer
    )
    (sent,) = gmail.sent
    assert (sent["To"], sent["In-Reply-To"], sent["Subject"]) == ("chair@example.com", "<invite@gmail.test>", "Accepted: Voyage planning")
    (calendar,) = [part for part in sent.walk() if part.get_content_type() == "text/calendar"]
    assert calendar.get_param("method") == "REPLY"
    body = calendar.get_content()
    assert "UID:voyage-1@example.com" in body and "ATTENDEE;PARTSTAT=ACCEPTED:mailto:captain@gmail.com" in body


async def test_a_stopped_read_frees_a_connection_the_server_never_answers(black_hole):
    """The hang the read limit exists for, through the engine: the stop shuts the socket, so the thread
    blocked on the greeting returns at once instead of holding the source for hours."""
    import asyncio

    from flow_sdk.ingest.read_run import ReadRun, ReadStopped, enter, leave

    run = ReadRun(SimpleNamespace(id="black-hole", provider="gmail"), trigger="pull", register=False)
    run.limit_s = 0.2
    token = enter(run)
    try:
        async with GmailSource(_silent_binding(black_hole)) as source:
            with pytest.raises(ReadStopped):
                await run.read(source.fetch)
    finally:
        leave(token)
    conn, _ = await asyncio.to_thread(black_hole.accept)
    assert await asyncio.to_thread(conn.recv, 1) == b""  # the client shut its side; a hang here is the bug


async def _exchange(gmail) -> tuple[DataSource, Conversation, str]:
    """One Gmail thread Dana wrote in first and Amit last."""
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    await get_or_create_local_user()  # who we are, so that our own copies read as ours
    tag = uuid.uuid4().hex[:8]
    for n, person in enumerate(("Dana", "Amit"), 1):
        gmail.deliver(_raw(message_id=f"<{person}-{tag}@x>", in_reply_to="", sender=f"{person} <{person.lower()}@example.com>",
                           date=f"Tue, {n} Sep 2025 12:00:00 +0000"), "7788")
    source = make_data_source("gmail", config={"address": f"{tag}@gmail.com"})
    await source.save()
    await sync_source(source, now=READ_AT)
    for item in sorted(await SourceItem.get_all({"data_source_id": str(source.id)}), key=lambda i: i.occurred_at):
        await project_source_item(item, source=source, notify=False, announce=False)
    return source, await _conversation_of(source, f"<Amit-{tag}@x>"), tag


async def _message_of(source, message_id) -> FlowMessage:
    (item,) = await SourceItem.get_all({"data_source_id": str(source.id), "external_id": message_id})
    return await FlowMessage.get_one({"source_item_id": str(item.id)})


async def test_quoting_an_older_message_writes_to_its_author_and_copies_everybody_else(gmail):
    source, conversation, tag = await _exchange(gmail)
    assert conversation.address == ["dana@example.com", "amit@example.com"]

    await conversation.send("Thanks, Dana.", reply_to=await _message_of(source, f"<Dana-{tag}@x>"))
    assert (gmail.sent[0]["To"], gmail.sent[0]["Cc"]) == ("dana@example.com", "amit@example.com")

    # Our own message to Dana, answered again: still to Dana, still a copy to Amit.
    (own,) = await SourceItem.get_all({"data_source_id": str(source.id), "external_id": str(gmail.sent[0]["Message-ID"])})
    await project_source_item(own, source=source, notify=False, announce=False)
    await conversation.send("One more thing.", reply_to=await _message_of(source, own.external_id))
    assert (gmail.sent[1]["To"], gmail.sent[1]["Cc"]) == ("dana@example.com", "amit@example.com")

    # Nothing quoted: to who wrote last, a copy to the other.
    await conversation.send("Thanks, both.")
    assert (gmail.sent[2]["To"], gmail.sent[2]["Cc"]) == ("amit@example.com", "dana@example.com")


async def test_a_new_mail_goes_to_every_recipient_it_names(gmail):
    async with GmailSource(_binding()) as source:
        await source.send(MessageData(text="Ahoy.", recipients=source.people("sailor@example.com, mate@example.com")))
    (sent,) = gmail.sent
    assert [a.addr_spec for a in sent["To"].addresses] == ["sailor@example.com", "mate@example.com"] and sent["Cc"] is None
