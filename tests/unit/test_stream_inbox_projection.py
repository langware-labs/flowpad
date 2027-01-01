"""The stream inbox projection — lookup identity, subject threading, self-authorship.

The pure half is table-tested here. The projection round-trip (SourceItem →
Conversation + FlowMessage) is covered by the DB-backed tests below.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.sources.values.subject import normalize_subject
from flow_sdk.stream_inbox.projection import (
    channel_of,
    is_message,
    thread_key_for,
)


async def _trust(channel: str, address: str) -> None:
    """The user trusts this sender: its messages are processed and announced on arrival."""
    from flow_sdk.builtin.user import User
    from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile

    await (await User.upsert_contact(profile=ContactProfile(channel=channel, address=address))).set_trusted(True)


class TestEnvelope:
    """The bubble renders a message's header from `FlowMessage.envelope`; the projection
    reads it from the item's payload, lifting a row the migration has not reached."""

    def test_an_unmigrated_email_row_yields_its_header(self):
        from flow_sdk.stream_inbox.projection import _envelope_of

        row = SimpleNamespace(
            origin=None, data=None, provider="gmail", kind="content.message.email",
            external_id="m1", name="Hi", author_external_id="ada@x.test", author_display="Ada",
            recipients=["Bo <bo@x.test>"], occurred_at="2026-07-30T10:00:00+00:00",
        )
        envelope = _envelope_of(row, SimpleNamespace(channel="gmail", account_key="me@x.test"))
        assert envelope.subject == "Hi" and envelope.sender.address == "ada@x.test"
        assert [p.name for p in envelope.recipients] == ["Bo"] and envelope.sent_at.year == 2026

    def test_a_feed_item_has_no_envelope(self):
        from flow_sdk.stream_inbox.projection import _envelope_of

        row = SimpleNamespace(origin=None, data=None, provider="rss", kind="content.feed.item", external_id="e")
        assert _envelope_of(row, None) is None


class TestNormalizeSubject:
    @pytest.mark.parametrize("raw", [
        "Q3 planning",
        "Re: Q3 planning",
        "RE: Q3 planning",
        "Fwd: Q3 planning",
        "FW: Q3 planning",
        "Re: Fwd: RE:  Q3   planning",
        "[team] Re: Q3 planning",
        "[EXTERNAL] Fwd: Q3 planning",
    ])
    def test_reply_and_forward_forms_share_one_key(self, raw):
        assert normalize_subject(raw) == "q3 planning"

    @pytest.mark.parametrize("raw", ["AW: hallo", "SV: hallo", "Antw: hallo",
                                     "RES: hallo", "TR: hallo", "回复: hallo"])
    def test_non_english_prefixes_do_not_fork_the_thread(self, raw):
        # A two-entry English list silently forks every non-English thread —
        # this is the regression that list exists to prevent.
        assert normalize_subject(raw) == "hallo"

    def test_an_empty_subject_is_not_an_error(self):
        assert normalize_subject("") == ""
        assert normalize_subject(None) == ""

    def test_a_bracket_is_not_stripped_from_the_middle(self):
        assert normalize_subject("Re: build [ci] failed") == "build [ci] failed"


class TestThreadKey:
    def test_the_native_handle_wins_over_the_subject(self):
        item = SimpleNamespace(thread_key="1889abc")
        assert thread_key_for(item, "Re: whatever") == "1889abc"

    def test_the_subject_is_the_fallback(self):
        item = SimpleNamespace(thread_key=None)
        assert thread_key_for(item, "Re: Q3 planning") == "q3 planning"


class TestLookupIdentity:
    """Identity converges by LOOKUP now — `find_existing` over the natural key
    `(channel, thread_key)` — with ordinary uuid4 ids. The invariants the old
    derived ids carried are re-pinned at the row level in
    `test_flow_message_reference_row.py::test_message_thread_resolves_by_natural_key`
    (same key = one row; another channel = a miss)."""

    def test_channel_falls_back_to_provider_for_rows_predating_the_field(self):
        assert channel_of(SimpleNamespace(channel="gmail", provider="agent")) == "gmail"
        assert channel_of(SimpleNamespace(channel="", provider="agent")) == "agent"
        assert channel_of(SimpleNamespace(channel=None, provider=None)) == ""


class TestKindGate:
    """`kind` is what separates a message from a document.

    Regression: the first live run had no gate, so 344 Hacker News stories
    were projected into the Stream Inbox as conversations. A feed entry is an
    article; only `content.message.*` belongs in a stream inbox.
    """

    @pytest.mark.parametrize("kind", ["content.message.email", "content.message.chat",
                                      "CONTENT.MESSAGE.EMAIL", " content.message.email "])
    def test_messages_are_projected(self, kind):
        assert is_message(SimpleNamespace(kind=kind))

    @pytest.mark.parametrize("kind", ["content.feed.item", "content.document", "", None])
    def test_everything_else_is_not(self, kind):
        assert not is_message(SimpleNamespace(kind=kind))

    def test_a_lookalike_prefix_does_not_slip_through(self):
        # Hierarchy match, not `startswith` — `content.messages` is a different
        # subtree and must not be mistaken for a descendant.
        assert not is_message(SimpleNamespace(kind="content.messagestore.x"))

    @pytest.mark.asyncio
    async def test_a_feed_item_projects_to_nothing(self):
        from flow_sdk.stream_inbox.projection import project_source_item

        # Returns before touching the DB — no source lookup, no conversation.
        assert await project_source_item(
            SimpleNamespace(kind="content.feed.item", id="x", data_source_id="s")
        ) is None


class TestConcurrentPlacement:
    """Two lanes CAN project the same item at once — sync ingest and the
    projected-tag handler race in production, and the lookup-then-create
    without a lock minted the same message twice (observed live: one item,
    two FlowMessages, 0.4s apart). Placement is double-checked under the
    shared lock, so the pair must converge on ONE row."""

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_two_concurrent_projections_place_one_message(self):
        import asyncio

        from flow_sdk.builtin.data_source import DataSource
        from flow_sdk.builtin.flow_message import FlowMessage
        from flow_sdk.builtin.source_item import SourceItem
        from flow_sdk.stream_inbox.projection import project_source_item

        source = DataSource(
            name=f"race {uuid.uuid4().hex[:8]}", provider="telegram", channel="telegram",
            account_key=f"@bot-{uuid.uuid4().hex[:8]}",
        )
        await source.save()
        item = SourceItem(
            kind="content.message.chat", provider="telegram",
            data_source_id=str(source.id),
            external_id=f"1/{uuid.uuid4().hex[:8]}", thread_key="1",
            name="race", body="hello race",
            author_external_id="7", author_display="Someone",
        )
        await item.save()
        await _trust("telegram", "7")

        # `known_unplaced=True` on both mimics the worst case: each lane has
        # already "proved" there is no row before either inserted.
        results = await asyncio.gather(
            project_source_item(item, source=source, known_unplaced=True,
                                notify=False, recount=False, announce=False),
            project_source_item(item, source=source, known_unplaced=True,
                                notify=False, recount=False, announce=False),
        )
        assert all(r is not None for r in results)
        rows = await FlowMessage.get_all({"source_item_id": str(item.id)})
        assert len(rows) == 1, f"one item must place one message, got {len(rows)}"
        assert {r[0] for r in results} == {str(rows[0].id)}, "both lanes must converge on the same id"

    async def test_messages_of_one_thread_placed_at_once_keep_every_sender(self):
        """Each placement adds its sender to the conversation. On copies of its own, the later save dropped the
        other's, and a reply left that person out."""
        import asyncio

        from flow_sdk.builtin.conversation import Conversation
        from flow_sdk.builtin.data_source import DataSource
        from flow_sdk.stream_inbox.projection import conversation_of

        uid = uuid.uuid4().hex[:8]
        source = DataSource(name=f"race-{uid}", provider="agent", channel="gmail", account_key=f"{uid}@x.test",
                            config={"connector": "gmail", "harness": "claude"})
        await source.save()

        async def place(who: str) -> str:
            item = SourceItem(id=str(uuid.uuid4()), data_source_id=source.id, provider="agent", kind="content.message.email",
                              external_id=f"<{who}-{uid}@x>", thread_key=f"race-{uid}", name="hi", body="hi",
                              author_external_id=f"{who}@x.test", occurred_at="2026-09-17T10:00:00+00:00")
            await item.save(notify=False)
            return await conversation_of(item, source=source)

        first = await place("ann")
        assert set(await asyncio.gather(*(place(who) for who in ("ben", "cat", "dan")))) == {first}
        assert sorted((await Conversation.get_by_id(first)).address) == [f"{w}@x.test" for w in ("ann", "ben", "cat", "dan")]

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_two_concurrent_projections_announce_once(self, monkeypatch):
        import asyncio

        from flow_sdk.builtin.data_source import DataSource
        from flow_sdk.builtin.source_item import SourceItem
        from flow_sdk.stream_inbox.projection import project_source_item

        source = DataSource(
            name=f"race {uuid.uuid4().hex[:8]}", provider="telegram", channel="telegram",
            account_key=f"@bot-{uuid.uuid4().hex[:8]}",
        )
        await source.save()
        item = SourceItem(
            kind="content.message.chat", provider="telegram",
            data_source_id=str(source.id),
            external_id=f"1/{uuid.uuid4().hex[:8]}", thread_key="1",
            name="race", body="hello race",
            author_external_id="7", author_display="Someone",
        )
        await item.save()
        await _trust("telegram", "7")
        projected = []
        monkeypatch.setattr(
            "flow_sdk.stream_inbox.stream_inbox_on_tag.emit_projected_tag",
            lambda projected_item: projected.append(str(projected_item.id)),
        )

        await asyncio.gather(
            project_source_item(item, source=source, known_unplaced=True,
                                notify=False, recount=False),
            project_source_item(item, source=source, known_unplaced=True,
                                notify=False, recount=False),
        )

        assert projected == [str(item.id)]


class TestSenderMapping:
    """`_sender_for` decides whether a message counts as unread.

    Both unread formulas gate on the sender, so getting this wrong makes your
    own Sent mail show as unread mail from a stranger.
    """

    @pytest.mark.asyncio
    async def test_an_external_sender_is_never_empty(self):
        from flow_sdk.stream_inbox.projection import _sender_for

        item = SourceItem(author_external_id="heidi@example.com", author_display="Heidi")
        source = SimpleNamespace(account_key="me@example.com")
        sender, name = await _sender_for(item, source, "gmail")
        # A message with no sender is never counted unread at all, so a stranger
        # must still be named — typed, and on the wire as `<channel>:<address>`.
        assert (sender.kind, sender.wire_id) == ("external", "gmail:heidi@example.com")
        assert name == "Heidi"

    @pytest.mark.asyncio
    async def test_an_unknown_author_still_yields_a_sender(self):
        from flow_sdk.stream_inbox.projection import _sender_for

        sender, _ = await _sender_for(
            SourceItem(author_external_id=None, author_display=None),
            SimpleNamespace(account_key="me@example.com"), "gmail",
        )
        assert (sender.kind, sender.wire_id) == ("external", "gmail:unknown")

    @pytest.mark.asyncio
    async def test_our_own_address_maps_to_the_local_user(self, monkeypatch):
        from flow_sdk.stream_inbox import projection

        monkeypatch.setattr(
            "flow_sdk.builtin.user.User.get_local",
            classmethod(lambda cls: _resolved(SimpleNamespace(id="local-42"))),
        )
        item = SourceItem(author_external_id="Me@Example.com", author_display="Me")
        source = SimpleNamespace(account_key="me@example.com")
        sender, _ = await projection._sender_for(item, source, "gmail")
        # Case-insensitive: providers do not agree on address casing.
        assert (sender.kind, sender.id) == ("user", "local-42")


def _resolved(value):
    async def _coro():
        return value
    return _coro()


class TestPermalinkDerivation:
    """The connector supplies no link for Gmail, so the system derives one.

    Deliberately a FORMULA, never a model-composed string: `permalink` is a
    digested field, so a URL formatted differently on the next poll would
    rewrite the whole corpus.
    """

    @staticmethod
    def _permalink(channel: str, external_id: str, thread_key: str) -> str:
        from flow_sdk.builtin.data_driver import DataDriver

        channel_type = DataDriver.loaded(channel)
        return channel_type.cls.permalink(external_id, thread_key) if channel_type else ""

    def test_gmail_addresses_by_thread(self):
        assert self._permalink("gmail", "msg-1", "thread-9").endswith("#all/thread-9")

    def test_it_falls_back_to_the_message_id(self):
        assert self._permalink("gmail", "msg-1", "").endswith("#all/msg-1")

    def test_it_is_stable_across_calls(self):
        assert self._permalink("gmail", "m", "t") == self._permalink("gmail", "m", "t")

    def test_an_unknown_channel_yields_no_link(self):
        # Better an inert badge than a URL that 404s.
        assert self._permalink("slack", "m", "t") == ""
        assert self._permalink("no-such-channel", "m", "t") == ""
        assert self._permalink("gmail", "", "") == ""


class TestDisplayName:
    def test_a_name_is_extracted_from_the_rfc_form(self):
        from flow_sdk.stream_inbox.projection import display_name_of

        assert display_name_of('"Ada Lovelace" <ada@x.io>', "ada@x.io") == "Ada Lovelace"
        assert display_name_of("Ada Lovelace <ada@x.io>", "ada@x.io") == "Ada Lovelace"

    def test_a_bare_address_stays_the_address(self):
        from flow_sdk.stream_inbox.projection import display_name_of

        assert display_name_of("ada@x.io", "ada@x.io") == "ada@x.io"

    def test_an_empty_display_falls_back_to_the_address(self):
        from flow_sdk.stream_inbox.projection import display_name_of

        # Never render an empty byline.
        assert display_name_of("", "ada@x.io") == "ada@x.io"


class TestSelfAddresses:
    def test_identities_and_the_legacy_account_key_both_count(self):
        from flow_sdk.stream_inbox.projection import self_addresses

        source = SimpleNamespace(
            account_identities=["Me@Example.com", "alias@example.com"],
            account_key="gmail-primary",
        )
        assert self_addresses(source) == {"me@example.com", "alias@example.com", "gmail-primary"}

    def test_an_alias_maps_to_the_local_user_too(self):
        # One mailbox commonly answers to several addresses; mail I sent from
        # an alias is still mine.
        from flow_sdk.stream_inbox.projection import self_addresses

        source = SimpleNamespace(account_identities=["a@x.io", "b@x.io"], account_key="")
        assert "b@x.io" in self_addresses(source)


class TestProjectedAnnounce:
    """`stream_inbox.*.message.projected` means ARRIVAL. The reconcile sweep and the
    `.created` handler both reach `_place_message` for the same item; only the
    call that created the row may announce, or every message is announced
    twice and an agent mailbox answers it twice."""

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_sweep_first_then_created_handler_announces_once(self, monkeypatch):
        from types import SimpleNamespace

        import flow_sdk.stream_inbox.stream_inbox_on_tag as tags_mod
        from flow_sdk.builtin.data_source import DataSource
        from flow_sdk.builtin.source_item import SourceItem
        from flow_sdk.stream_inbox.projection import _on_item, project_source_item

        announced: list[str] = []
        monkeypatch.setattr(tags_mod, "emit_projected_tag", lambda item: announced.append(item.id))

        source = DataSource(
            name=f"once {uuid.uuid4().hex[:8]}", provider="telegram", channel="telegram",
            account_key=f"@bot-{uuid.uuid4().hex[:8]}",
        )
        await source.save()
        item = SourceItem(
            kind="content.message.chat", provider="telegram",
            data_source_id=str(source.id),
            external_id=f"1/{uuid.uuid4().hex[:8]}", thread_key="1",
            name="once", body="hello once",
            author_external_id="7", author_display="Someone",
        )
        await item.save()
        await _trust("telegram", "7")

        # The sweep gets there first and places (and announces) the row …
        await project_source_item(item, source=source, notify=False, recount=False, announce=True)
        # … then the `.created` handler arrives for the same item.
        await _on_item(SimpleNamespace(tag="ingest.telegram.item.created", data={"entity_id": str(item.id)}))

        assert announced == [str(item.id)], f"announced {len(announced)} times for one placement"


class TestArrivalBurst:
    """120 arrivals each opened nine or ten write transactions at once: the writer lock was saturated and the
    stream inbox stood still for a minute."""

    @staticmethod
    async def _arrivals(name: str, count: int) -> list[SourceItem]:
        from flow_sdk.builtin.data_source import DataSource

        uid = uuid.uuid4().hex[:8]
        source = DataSource(name=f"{name} {uid}", provider="telegram", channel="telegram", account_key=f"@{name}-{uid}")
        await source.save()
        items = [
            SourceItem(
                kind="content.message.chat", provider="telegram", data_source_id=str(source.id),
                external_id=f"{uid}/{n}", thread_key=uid, name="burst", body=f"{name} {n}",
                author_external_id="7", author_display="Someone", occurred_at=f"2026-09-17T10:00:0{n}+00:00",
            )
            for n in range(count)
        ]
        for item in items:
            await item.save(notify=False)
        return items

    @staticmethod
    def _arrive(item: SourceItem) -> None:
        from flow_sdk.tags import emit_tag

        emit_tag("ingest.telegram.item.created", f"source_item:{item.id}",
                 {"entity_id": str(item.id), "source_id": str(item.data_source_id)})

    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_each_message_is_one_transaction_and_a_failed_one_stops_no_other(self, monkeypatch):
        import asyncio
        import json

        import flow_sdk.app.actions.materialize_flow_message as materializer
        import flow_sdk.core.network.resource_tracker as resource_tracker
        import flow_sdk.stream_inbox.projection as projection
        from flow_sdk.api.api_types.messages import OperationType
        from flow_sdk.builtin.conversation import Conversation
        from flow_sdk.builtin.flow_message import FlowMessage
        from flow_sdk.db import get_db_driver
        from flow_sdk.db.drivers.sqlite.sqlite_driver import _standalone_session_var
        from flow_sdk.fs_store.fs_record import FSRecord
        from flow_sdk.fs_store.operations.conversation import message_pointers
        from flow_sdk.fs_store.type_id import TypeId
        from flow_sdk.tags import drain, on_tag

        items = await self._arrivals("burst", 5)
        bad = items[2]
        driver = get_db_driver()
        opened: list[asyncio.Task] = []
        writers: list[int] = []
        told: list[str] = []
        open_factory, materialize = driver.session_factory, materializer.materialize_flow_message
        handle, project = resource_tracker.handle_entity_op, projection.project_source_item
        running = most = 0

        def opening():
            opened.append(asyncio.current_task())
            return open_factory()

        async def counted(payload, *args, **kwargs):
            before = opened.count(asyncio.current_task())
            message = await materialize(payload, *args, **kwargs)
            writers.append(opened.count(asyncio.current_task()) - before)
            if payload["source_item_id"] == str(bad.id):
                raise RuntimeError("this one fails")
            return message

        async def heard(op):
            if op.op == OperationType.CREATE.value and isinstance(op.data, FlowMessage):
                assert _standalone_session_var.get() is None, "announced before it is committed"
                told.append(op.data.text)
            await handle(op)

        async def one_at_a_time(item, **kwargs):
            nonlocal running, most
            running += 1
            most = max(most, running)
            try:
                return await project(item, **kwargs)
            finally:
                running -= 1

        monkeypatch.setattr(driver, "session_factory", opening)
        monkeypatch.setattr(materializer, "materialize_flow_message", counted)
        monkeypatch.setattr(resource_tracker, "handle_entity_op", heard)
        monkeypatch.setattr(projection, "project_source_item", one_at_a_time)
        unsubscribe = on_tag("ingest.telegram.item.created", projection._on_item)
        try:
            for item in items:
                self._arrive(item)
            await drain()
        finally:
            unsubscribe()

        good = [item for item in items if item is not bad]
        assert most == 1, f"{most} items of one source were projected at once"
        assert writers == [0] * len(items), "a message opened write transactions beside its own"
        assert told == [item.body for item in good]
        assert await FlowMessage.get_one({"source_item_id": str(bad.id)}) is None
        placed = [await FlowMessage.get_one({"source_item_id": str(item.id)}) for item in good]
        conversation = await Conversation.get_by_id(placed[0].conversation_id)
        in_order = [str(message.id) for message in placed]
        assert [TypeId(pointer["typeid"]).id for pointer in json.loads(conversation.message_ids)] == in_order
        assert [p.id for p in message_pointers(FSRecord(type="conversation", id=str(conversation.id)))] == in_order

    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_a_source_that_waits_holds_back_only_its_own_messages(self, monkeypatch):
        import asyncio

        import flow_sdk.stream_inbox.projection as projection

        slow, quick = await self._arrivals("slow", 2), await self._arrivals("quick", 2)
        answered, quick_done = asyncio.Event(), asyncio.Event()
        order: list[str] = []

        async def project(item, **_kwargs):
            if item.body == "slow 0":
                await answered.wait()
            order.append(item.body)
            if item.body == "quick 1":
                quick_done.set()

        monkeypatch.setattr(projection, "project_source_item", project)
        events = [
            SimpleNamespace(tag="ingest.telegram.item.created",
                            data={"entity_id": str(item.id), "source_id": str(item.data_source_id)})
            for item in [*slow, *quick]
        ]
        burst = asyncio.gather(*(projection._on_item(event) for event in events))
        await quick_done.wait()
        assert order == ["quick 0", "quick 1"]
        answered.set()
        await burst
        assert order[2:] == ["slow 0", "slow 1"]


class TestSweepPerSource:
    """Every pass ends in `sync.completed`, and a backfill sweep outlives the next pass. Run
    concurrently, each sweep re-walked the same unplaced backlog: a help desk's first pass piled up
    20 of them and the live ticket missed its turn (helpdesk_ten_turns turn 1)."""

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_syncs_during_a_sweep_coalesce_into_one_more_round(self, monkeypatch):
        import asyncio

        import flow_sdk.stream_inbox.projection as projection

        running: dict[str, int] = {}
        overlap = 0
        rounds: list[str] = []
        release = asyncio.Event()

        async def sweep(source_id):
            nonlocal overlap
            running[source_id] = running.get(source_id, 0) + 1
            overlap = max(overlap, running[source_id])
            rounds.append(source_id)
            if len(rounds) == 1:
                await release.wait()
            running[source_id] -= 1
            return 0

        monkeypatch.setattr(projection, "reconcile_source", sweep)
        sync = lambda sid: projection._on_sync(SimpleNamespace(data={"source_id": sid}))  # noqa: E731

        first = asyncio.ensure_future(sync("a"))
        await asyncio.sleep(0)
        # Five passes complete while the first sweep runs; another source is not held up.
        await asyncio.gather(*(sync("a") for _ in range(5)), sync("b"))
        release.set()
        await first

        assert overlap == 1, "two sweeps of one source ran at once"
        assert rounds.count("b") == 1
        assert rounds.count("a") == 2, f"one sweep plus ONE catch-up round, got {rounds.count('a')}"

        await sync("a")  # the table is released: a later sync sweeps again
        assert rounds.count("a") == 3
