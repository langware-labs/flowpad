"""A Gmail source signed in with Google reads, marks and sends through the Gmail API, and behaves as one with an
app password does over IMAP: the same contract checks, the same channel suite, and the same names for the same mail."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest
from pydantic import SecretStr

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.ingest.channel_suite import CASES
from flow_sdk.ingest.channel_suite import Subject as Channel
from flow_sdk.ingest.driver_registry import load_module
from flow_sdk.ingest.driver_runtime import binding_of
from flow_sdk.ingest.suite import connected
from flow_sdk.ingest.sync import sync_source
from flow_sdk.sources import UserProfile
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.errors import InvalidCursor, NotFound, SignInRefused, SourceUnavailable
from flow_sdk.sources.testing import Subject, checks_for
from flow_sdk.sources.values.items import EmailMessageData, MessageData
from flow_sdk.stream_inbox.projection import is_self_address

HERE = Path(__file__).parent
ApiDouble = load_module(HERE, "api_double").ApiDouble
over_imap = load_module(HERE, "test_gmail_source")
ADDRESS, INVITE_ICS, LOG, MAP, GmailSource = over_imap.ADDRESS, over_imap.INVITE_ICS, over_imap.LOG, over_imap.MAP, over_imap.GmailSource
_attachment, _raw, black_hole, imap_mailbox = over_imap._attachment, over_imap._raw, over_imap.black_hole, over_imap.gmail

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


@pytest.fixture
def google(monkeypatch):
    with ApiDouble() as double:
        monkeypatch.setattr(DataDriver.loaded("gmail"), "credentials_for", double.credentials)
        yield double


async def _source(google, **config) -> GmailSource:
    return GmailSource(SourceBinding(config={**google.config, **config}, credentials=await google.credentials(None)))


def _mail(message_id: str, *, minutes_ago: int = 5, **fields) -> bytes:
    sent = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return _raw(message_id=message_id, in_reply_to="", date=format_datetime(sent), **fields)


@pytest.mark.parametrize("check", checks_for(GmailSource), ids=str)
async def test_conformance(check, google, black_hole):
    for n in (1, 2, 3):
        google.mailbox.deliver(_raw(message_id=f"<m{n}@x>", in_reply_to="", date=f"Tue, {n} Sep 2025 12:00:00 +0000"), "9988")
    google.mailbox.deliver(_raw(message_id="<files@x>", in_reply_to="", files=(LOG, MAP)), "9989", labels=("SENT",))
    probe = await _source(google)
    binding = SourceBinding(config=google.config, credentials=await google.credentials(None))
    silent = SourceBinding(
        config={**google.config, "base_url": f"http://127.0.0.1:{black_hole.getsockname()[1]}"}, credentials=binding.credentials
    )
    await check.run(Subject(
        source=lambda: GmailSource(binding),
        seeded=tuple(probe.origin(f"<m{n}@x>") for n in (1, 2, 3)),
        conversation=probe.thread_origin("9988"),
        recipient=UserProfile(origin=probe.origin("sailor@example.com"), address="sailor@example.com"),
        inbound_file=_attachment(probe, "<files@x>", 1),
        inbound_bytes=MAP[2],
        silent=lambda: GmailSource(silent),
    ))


@pytest.mark.parametrize("case", [
    pytest.param(case, id=case.name, marks=[pytest.mark.long, pytest.mark.timeout(60)] if stress else [])  # do not increase timeout without approval
    for stress in (False, True) for case in CASES.chosen(GmailSource.capabilities, stress=stress)
])
async def test_the_channel_suite(case, google):
    async with connected(google, Channel, allowed_senders=[google.sender]) as subject:
        await case.run(subject)


async def _held(source) -> dict[str, SourceItem]:
    return {item.external_id: item for item in await SourceItem.get_all({"data_source_id": str(source.id)}) or []}


async def _read(source) -> None:
    await sync_source(await DataSource.get_one({"id": source.id}))


async def test_a_source_that_leaves_imap_keeps_its_mail_and_its_threads(google, imap_mailbox, monkeypatch):
    """The app password's cursor means nothing to the API: the window is read again, onto the same items."""
    first, later = _mail("<first@x>"), _mail("<later@x>")
    imap_mailbox.deliver(first, "9988")
    async with connected(google, Channel) as subject:
        by_sign_in = google.credentials
        monkeypatch.setattr(DataDriver.loaded("gmail"), "credentials_for", _app_password)
        await _read_from(subject.source, None)
        (before,) = (await _held(subject.source)).values()

        google.mailbox.deliver(first, "9988")
        google.mailbox.deliver(later, "9988")
        monkeypatch.setattr(DataDriver.loaded("gmail"), "credentials_for", by_sign_in)
        await _read(subject.source)

        held = await _held(subject.source)
        assert sorted(held) == ["<first@x>", "<later@x>"] and held["<first@x>"].id == before.id
        assert {item.data.conversation.key for item in held.values()} == {f"{ADDRESS.casefold()}:9988"}


async def _app_password(_row):
    return ResolvedSecrets(shape=AuthShape.ENV, values={"GMAIL_APP_PASSWORD": SecretStr("app-pass")})


async def _read_from(source, cursor) -> None:
    row = await DataSource.get_one({"id": source.id})
    row.cursor = cursor
    await row.save_runtime()
    await _read(source)


async def test_what_happened_while_the_position_expired_is_followed(google):
    async with connected(google, Channel) as subject:
        kept, put_away, deleted = (google.mailbox.deliver(_mail(f"<{n}@x>"), str(i)) for i, n in enumerate(("kept", "away", "gone"), 1))
        await _read(subject.source)
        assert sorted(await _held(subject.source)) == ["<away@x>", "<gone@x>", "<kept@x>"]

        google.mailbox.label(put_away, remove=["INBOX"])
        google.mailbox.label(deleted, add=["TRASH"], remove=["INBOX"])
        google.mailbox.deliver(_mail("<new@x>"), "4")
        google.mailbox.known_since = google.mailbox.number  # Google forgot the changes since the last read
        await _read(subject.source)

        held = await _held(subject.source)
        assert sorted(held) == ["<away@x>", "<kept@x>", "<new@x>"]
        assert held["<away@x>"].archived and not held["<kept@x>"].archived
        row = await DataSource.get_one({"id": subject.source.id})
        assert row.health == "ok" and row.cursor == f"history:{google.mailbox.number}"
        # An idle mailbox costs two calls: whose it is, and what changed.
        google.mailbox.calls.clear()
        await _read(subject.source)
        assert google.mailbox.calls == ["GET profile", "GET history"]
        assert kept in google.mailbox.messages


async def test_a_change_made_in_gmail_is_reported_and_our_own_mail_is_not(google):
    async with connected(google, Channel) as subject:
        ids = {n: google.mailbox.deliver(_mail(f"<{n}@x>"), str(i)) for i, n in enumerate(("read", "away", "gone"), 1)}
        await _read(subject.source)
        google.mailbox.label(ids["read"], remove=["UNREAD"])
        google.mailbox.label(ids["away"], remove=["INBOX"])
        google.mailbox.label(ids["gone"], add=["TRASH"], remove=["INBOX"])
        google.mailbox.deliver(_mail("<ours@x>"), "5", labels=("SENT",))
        await _read(subject.source)

        held = await _held(subject.source)
        assert sorted(held) == ["<away@x>", "<read@x>"]
        assert held["<read@x>"].read and held["<away@x>"].archived and not held["<read@x>"].archived

        google.mailbox.label(ids["away"], add=["INBOX"])
        await _read(subject.source)
        assert not (await _held(subject.source))["<away@x>"].archived


async def test_a_reply_lands_in_the_thread_and_is_known_by_the_name_gmail_gave_it(google):
    google.mailbox.deliver(_mail("<question@x>", subject="Treasure"), "9988")
    async with await _source(google) as source:
        sent = await source.reply(source.origin("<question@x>"), MessageData(text="Under the mast."))
        again = await source.send(MessageData(text="And bring a spade.", conversation=source.thread_origin("9988")))
        fresh = await source.send(EmailMessageData(text="Hello", subject="New", recipients=source.people("ada@x.test")))
    first, second, third = google.mailbox.sent
    assert (first["To"], first["Subject"], first["In-Reply-To"]) == ("sailor@example.com", "Re: Treasure", "<question@x>")
    # The second continues our own mail: it goes to whoever that was written to.
    assert (second["To"], second["In-Reply-To"]) == ("sailor@example.com", sent.origin.key)
    assert [m.origin.key for m in (sent, again, fresh)] == [str(m["Message-ID"]) for m in google.mailbox.sent]
    assert sent.data.conversation == again.data.conversation == source.thread_origin("9988") != fresh.data.conversation
    assert third["To"] == "ada@x.test" and google.mailbox.messages[google.mailbox.named(fresh.origin.key)]["thread"] != f"{9988:x}"


async def test_answering_an_invite_mails_its_organizer(google):
    google.mailbox.deliver(over_imap._invite_raw(), "77")
    async with await _source(google) as source:
        await source.answer_invite(source.origin("<invite@gmail.test>"), INVITE_ICS.replace("REQUEST", "REPLY"), "Accepted: Voyage planning", "chair@example.com")
    (answer,) = google.mailbox.sent
    assert answer["To"] == "chair@example.com"
    # Beside the calendar part, the file: Gmail's API delivers a lone calendar alternative as plain text.
    assert {"text/calendar", "application/ics"} <= {p.get_content_type() for p in answer.walk()}


async def test_a_source_given_no_address_learns_whose_mailbox_it_is(google):
    """Signed in and left at that. Unknown, no invitation is ours to answer, and our own mail is a stranger's."""
    async with connected(google, Channel) as subject:
        row = await DataSource.get_one({"id": subject.source.id})
        row.config, row.account_key, row.account_identities = {k: v for k, v in row.config.items() if k != "address"}, "", []
        await row.save()
        await _read(row)
        row = await DataSource.get_one({"id": row.id})
        assert row.health == "ok" and is_self_address(row, ADDRESS)
        assert GmailSource.own_addresses(binding_of(row)) == (ADDRESS,)
    imap = SourceBinding(config=google.config, credentials=await _app_password(None))
    assert [who.address for who in await GmailSource(imap).whoami()] == [ADDRESS]


async def test_a_read_made_here_is_stored_in_gmail_only_when_the_source_says_so(google):
    google.mailbox.deliver(_mail("<mark@x>"), "1")
    driver, target = DataDriver.loaded("gmail"), (await _source(google)).origin("<mark@x>")
    assert await driver.mark_read(over_imap._row(**google.config), target, True) is False and google.unread("<mark@x>")
    row = over_imap._row(**google.config, mark_read_in_gmail=True)
    assert await driver.mark_read(row, target, True) is True and not google.unread("<mark@x>")
    assert await driver.mark_read(row, target, False) is True and google.unread("<mark@x>")
    with pytest.raises(NotFound):
        await driver.mark_read(row, (await _source(google)).origin("<nobody@x>"), True)


async def test_verify_names_the_account_and_refuses_another_ones_sign_in(google):
    assert (await (await _source(google)).verify()).ready
    assert (await (await _source(google, address="cap.tain+boat@googlemail.com")).verify()).ready
    other = await (await _source(google, address="someone@else.test")).verify()
    assert not other.ready and "captain@gmail.com" in other.detail and "someone@else.test" in other.detail


@pytest.mark.parametrize(("failure", "raised"), [
    ((403, "insufficientPermissions", "Request had insufficient authentication scopes."), SignInRefused),
    ((401, "authError", "Invalid Credentials"), SignInRefused),
    # Google says a mailbox asked too fast with a 403 as well: the next read tries again, nobody has to act.
    ((403, "userRateLimitExceeded", "Quota exceeded for quota metric 'Queries'"), SourceUnavailable),
])
async def test_a_refusal_says_what_fixes_it(google, failure, raised):
    google.mailbox.failing = failure
    async with await _source(google) as source:
        with pytest.raises(raised) as refused:
            await source.fetch()
    if raised is SignInRefused:
        assert (refused.value.connection.provider, refused.value.connection.group) == ("google", "gmail")


async def test_a_cursor_of_the_other_way_in_is_refused(google):
    async with await _source(google) as source:
        with pytest.raises(InvalidCursor):
            await source.fetch(GmailSource.resume_at("44", 7))
