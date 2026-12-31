"""The ``cloud_email`` data source: a hub-held mailbox in, SourceItems out.

Offline by construction: the source is handed a fake mailbox, and the application adapter is
proven against the real agent-mailbox driver with the hub seam patched. Three are about traps:

* the body is the hydrated ``text``, never the list call's ``preview`` — ``body`` is digested;
* the hub's ``after`` is EXCLUSIVE, so a message sharing the boundary second must not be dropped;
* a hub that is merely unreachable must not park the source, while a mailbox that is gone must.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.agent_mailbox_driver import AgentMailboxError
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.ingest.health import SourceHealth, classify
from flow_sdk.ingest.ingestor import ingest_items
from flow_sdk.ingest.testing import position
from flow_sdk.sources import UserProfile
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.errors import NotFound, SourceUnavailable
from flow_sdk.sources.files import local_file
from flow_sdk.sources.testing import Subject, checks_for
from flow_sdk.sources.values.items import FileItem, FileKind, MessageData, MessageFileData

CloudEmailSource = asset_module("cloud_email").CloudEmailSource
AppMailbox = asset_module("cloud_email", "transport").AppMailbox
mailbox_refusal = asset_module("cloud_email", "transport").mailbox_refusal

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

AGENT_ID = "11111111-1111-4111-8111-111111111111"
ADDRESS = "agent-7@mail.flowpad.ai"
LIST_ITEM = {
    "message_id": "<abc@mail.example>",
    "thread_id": "t-1",
    "inbox_id": ADDRESS,
    "sender": {"address": "joe@example.com", "name": "Joe Example"},
    "to": [{"address": ADDRESS, "name": None}],
    "subject": "Round trip",
    "preview": "Hello there, this is the tr…",
    "text": None,
    "html": None,
    "timestamp": "2026-08-04T08:28:47.206Z",
    "labels": ["received"],
    "in_reply_to": None,
}
FULL_TEXT = "Hello there, this is the truncated preview's full body, well past the cut."
#: What mail text loses and a file must not: leading spaces, a tab, a CRLF, trailing spaces.
PATCH = b"--- a/shop.py\n+++ b/shop.py\n@@ -1,2 +1,2 @@\n     keep = 1\n-\told\r\n+    new  \n"


def _at(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


class _Mailbox:
    """The mailbox a source is handed: a listing with an exclusive ``after`` and ``before``, newest
    first unless ``ascending``, hydration per id, send and reply. Records every call."""

    def __init__(self, messages=None, *, fail_hydration=False):
        self.messages, self.calls, self.fail_hydration, self.sent = list(messages or []), [], fail_hydration, 0
        #: The statuses the hub answers the next listings with, one each.
        self.failures: list[int] = []
        #: The bytes behind each attachment, by ``(message id, attachment id)``.
        self.files: dict[tuple[str, str], bytes] = {}

    async def list_messages(self, agent_id, **filters):
        self.calls.append(("list", agent_id, filters))
        if self.failures:
            raise mailbox_refusal(AgentMailboxError(self.failures.pop(0), "the service failed"))
        after, before = filters.get("after"), filters.get("before")
        rows = sorted(
            (
                m
                for m in self.messages
                if (not after or _at(m["timestamp"]) > _at(after)) and (not before or _at(m["timestamp"]) < _at(before))
            ),
            key=lambda m: m["timestamp"],
            reverse=filters.get("ascending") != "true",
        )
        start, limit = int(filters.get("page_token") or 0), int(filters.get("limit") or 25)
        more = {"next_page_token": str(start + limit)} if start + limit < len(rows) else {}
        return {"messages": rows[start : start + limit], "count": len(rows), **more}

    async def get_message(self, agent_id, message_id):
        self.calls.append(("get", agent_id, message_id))
        if self.fail_hydration:
            raise SourceUnavailable("boom")
        found = next((m for m in self.messages if m["message_id"] == message_id), None)
        if found is None:
            raise NotFound("no such message")
        return {**found, "text": found.get("text") or FULL_TEXT}

    async def get_attachment(self, agent_id, message_id, attachment_id):
        if (message_id, attachment_id) not in self.files:
            raise NotFound("no such attachment")
        return self.files[message_id, attachment_id]

    async def send(self, agent_id, body):
        self.calls.append(("send", agent_id, body))
        return self._file(f"t-new-{self.sent + 1}", None)

    async def reply(self, agent_id, message_id, body):
        self.calls.append(("reply", agent_id, message_id, body))
        parent = next((m for m in self.messages if m["message_id"] == message_id), None)
        if parent is None:
            raise NotFound("no such message")
        return self._file(parent["thread_id"], message_id)

    def _file(self, thread, replied):
        self.sent += 1
        sent = {
            **LIST_ITEM,
            "message_id": f"<sent-{self.sent}@x>",
            "thread_id": thread,
            "in_reply_to": replied,
            "timestamp": f"2026-08-05T00:00:0{self.sent}.000Z",
        }
        self.messages.append(sent)
        return {"message_id": sent["message_id"], "thread_id": thread}


def _row(**config):
    return SimpleNamespace(
        id=f"ds-{uuid.uuid4().hex[:8]}",
        provider="cloud_email",
        name="Agent mail",
        account_key=ADDRESS,
        account_identities=[ADDRESS],
        owner=None,
        config={"agent_id": AGENT_ID, "address": ADDRESS, **config},
    )


def _view(prior=None, *, cursor=None, window_start=None):
    return position(prior, cursor=cursor, window_start=window_start)


@pytest.fixture
def mailbox(monkeypatch):
    fake = _Mailbox([LIST_ITEM])
    monkeypatch.setattr(CloudEmailSource, "build", classmethod(lambda cls, binding: cls(binding, mailbox=fake)))
    return fake


@pytest.mark.parametrize("check", checks_for(CloudEmailSource), ids=str)
async def test_conformance(check):
    fake = _Mailbox(
        [{**LIST_ITEM, "message_id": f"<m{n}@x>", "timestamp": f"2026-08-04T08:2{n}:00.000Z"} for n in (1, 2, 3)]
    )
    fake.files["<m1@x>", "att-1"] = PATCH
    binding = SourceBinding(config={"agent_id": AGENT_ID, "address": ADDRESS})
    probe = CloudEmailSource(binding, mailbox=fake)
    await check.run(
        Subject(
            source=lambda: CloudEmailSource(binding, mailbox=fake),
            seeded=tuple(probe.origin(f"<m{n}@x>") for n in (1, 2, 3)),
            conversation=probe.origin(CloudEmailSource.thread_key(AGENT_ID, "t-1")),
            recipient=UserProfile(origin=probe.origin("joe@example.com"), address="joe@example.com"),
            inbound_file=FileItem(origin=probe.origin("<m1@x>#att-1"), data=MessageFileData(name="fix.patch")),
            inbound_bytes=PATCH,
        )
    )


class TestTheSource:
    def test_it_is_registered_and_its_channel_is_the_medium(self):
        driver = DataDriver.loaded("cloud_email")
        assert driver is not None and driver.channel_for(_row()) == "email", (
            "naming the transport would fork every thread"
        )

    async def test_items_are_scoped_to_the_agent_not_the_address(self, mailbox):
        (item,) = (await DataDriver.loaded("cloud_email").traverse(_row(), _view())).items
        assert item.origin_namespace.rsplit("/", 1)[-1] == AGENT_ID

    async def test_an_owner_bound_mailbox_resolves_its_agent_from_the_owner(self, mailbox):
        row = _row(agent_id="")
        row.owner = SimpleNamespace(type="agent", id=AGENT_ID)
        (item,) = (await DataDriver.loaded("cloud_email").traverse(row, _view())).items
        assert item.origin_namespace.rsplit("/", 1)[-1] == AGENT_ID and mailbox.calls[0][1] == AGENT_ID

    async def test_a_source_without_an_agent_cannot_poll(self, mailbox):
        with pytest.raises(Exception) as caught:
            await DataDriver.loaded("cloud_email").traverse(_row(agent_id=""), _view())
        assert classify(caught.value)[0] is SourceHealth.CONFIG_ERROR


class TestMapping:
    async def test_a_hub_email_becomes_a_source_item(self, mailbox):
        (item,) = (await DataDriver.loaded("cloud_email").traverse(_row(), _view())).items
        assert item.external_id == "<abc@mail.example>", "the RFC id, brackets intact"
        assert item.thread_key == f"{AGENT_ID}:t-1", "scoped to the mailbox, never the bare provider id"
        assert (item.name, item.kind, item.reply_to_external_id) == ("Round trip", "content.message.email", None)
        assert item.occurred_at == "2026-08-04T08:28:47.206000+00:00"

    async def test_the_sender_arrives_structured_and_is_not_re_parsed(self, mailbox):
        (item,) = (await DataDriver.loaded("cloud_email").traverse(_row(), _view())).items
        assert (item.author_external_id, item.author_display) == ("joe@example.com", "Joe Example")

    async def test_the_body_is_the_hydrated_text_never_the_preview(self, mailbox):
        (item,) = (await DataDriver.loaded("cloud_email").traverse(_row(), _view())).items
        assert item.body == FULL_TEXT and item.body != LIST_ITEM["preview"]

    async def test_attachments_land_on_this_machine_byte_for_byte(self, mailbox):
        mailbox.messages = [
            {
                **LIST_ITEM,
                "attachments": [
                    {
                        "attachment_id": "att-1",
                        "filename": "fix.patch",
                        "content_type": "text/x-patch",
                        "size": len(PATCH),
                        "inline": False,
                    },
                    {
                        "attachment_id": "att-2",
                        "filename": "map.png",
                        "content_type": "image/png",
                        "size": 264,
                        "inline": False,
                    },
                ],
            }
        ]
        mailbox.files["<abc@mail.example>", "att-1"] = PATCH
        async with CloudEmailSource(SourceBinding(config={"agent_id": AGENT_ID}), mailbox=mailbox) as source:
            (item,) = (await source.fetch()).items
        assert [
            (f.origin.key, f.data.name, f.data.media_type, f.data.size, f.data.as_) for f in item.data.attachments
        ] == [
            ("<abc@mail.example>#att-1", "fix.patch", "text/x-patch", len(PATCH), FileKind.DOCUMENT),
            ("<abc@mail.example>#att-2", "map.png", "image/png", 264, FileKind.IMAGE),
        ]
        (ingested,) = (await DataDriver.loaded("cloud_email").traverse(_row(), _view())).items
        patch, lost = (f.data for f in ingested.data.attachments)
        assert Path(patch.path).read_bytes() == PATCH
        assert lost.path is None and "no such attachment" in lost.fetch_error, "one lost file never loses the message"

    async def test_a_message_without_attachments_carries_none(self, mailbox):
        async with CloudEmailSource(SourceBinding(config={"agent_id": AGENT_ID}), mailbox=mailbox) as source:
            (item,) = (await source.fetch()).items
        assert item.data.attachments == ()


class TestFiles:
    async def test_the_channel_sends_no_files_and_says_so_before_any_io(self, mailbox, tmp_path):
        assert not CloudEmailSource.files.kinds
        (path := tmp_path / "map.png").write_bytes(b"png")
        with pytest.raises(ValueError, match="does not send files"):
            await DataDriver.loaded("cloud_email").send(
                _row(), thread_key="", to="joe@example.com", text="hi", files=(local_file(path),)
            )
        async with CloudEmailSource(SourceBinding(config={"agent_id": AGENT_ID}), mailbox=mailbox) as source:
            to = UserProfile(origin=source.origin("joe@example.com"), address="joe@example.com")
            with pytest.raises(ValueError, match="sends no files"):
                await source.send(MessageData(text="hi", recipients=(to,), attachments=(local_file(path),)))
        assert not [c for c in mailbox.calls if c[0] in ("send", "reply")]

    async def test_one_send_goes_to_several_with_cc_and_an_html_body(self, mailbox):
        """The Sunday report: To Eran, Cc Ami, the scoreboard as HTML — one Hub send, the Hub checks who."""
        await DataDriver.loaded("cloud_email").send(
            _row(),
            thread_key="",
            to="eran@langware.ai, joe@example.com",
            text="the week",
            subject="GTM weekly",
            cc="ami@langware.ai",
            html="<h1>the week</h1>",
        )
        (call,) = [c for c in mailbox.calls if c[0] == "send"]
        body = call[2]
        assert body["to"] == ["eran@langware.ai", "joe@example.com"]
        assert body["cc"] == ["ami@langware.ai"] and body["html"] == "<h1>the week</h1>"
        assert body["subject"] == "GTM weekly" and body["text"] == "the week"


class TestHydration:
    async def test_it_does_not_filter_to_received(self, mailbox):
        await DataDriver.loaded("cloud_email").traverse(_row(), _view())
        assert "labels" not in mailbox.calls[0][2]

    async def test_a_hydration_failure_keeps_the_cursor_put(self, mailbox):
        mailbox.fail_hydration = True
        result = await DataDriver.loaded("cloud_email").traverse(_row(), _view())
        assert result.items == [] and result.cursor is None, "the cursor moved past a message never read"


class TestCursor:
    async def test_it_advances_and_records_the_boundary(self, mailbox):
        result = await DataDriver.loaded("cloud_email").traverse(_row(), _view())
        assert result.cursor == CloudEmailSource.resume_at(LIST_ITEM["timestamp"], [LIST_ITEM["message_id"]])
        assert result.high_water.startswith("2026-08-04T08:28:47")

    async def test_the_after_parameter_is_nudged_behind_the_floor(self, mailbox):
        cursor = CloudEmailSource.resume_at(LIST_ITEM["timestamp"], [LIST_ITEM["message_id"]])
        await DataDriver.loaded("cloud_email").traverse(_row(), _view(cursor=cursor))
        filters = mailbox.calls[0][2]
        assert _at(filters["after"]) < _at(LIST_ITEM["timestamp"]) and filters["ascending"] == "true"

    async def test_a_message_already_seen_at_the_boundary_is_not_re_ingested(self, mailbox):
        cursor = CloudEmailSource.resume_at(LIST_ITEM["timestamp"], [LIST_ITEM["message_id"]])
        result = await DataDriver.loaded("cloud_email").traverse(_row(), _view(cursor=cursor))
        assert result.items == [] and result.unchanged is True

    async def test_a_second_message_in_the_same_second_still_arrives(self, mailbox):
        mailbox.messages.append({**LIST_ITEM, "message_id": "<def@mail.example>", "subject": "Sibling"})
        cursor = CloudEmailSource.resume_at(LIST_ITEM["timestamp"], [LIST_ITEM["message_id"]])
        result = await DataDriver.loaded("cloud_email").traverse(_row(), _view(cursor=cursor))
        assert [i.external_id for i in result.items] == ["<def@mail.example>"]
        assert result.cursor == CloudEmailSource.resume_at(
            LIST_ITEM["timestamp"], ["<abc@mail.example>", "<def@mail.example>"]
        )

    async def test_a_burst_sharing_a_second_does_not_stall_a_small_page(self):
        burst = [{**LIST_ITEM, "message_id": f"<b{n}@x>"} for n in range(3)]
        source = CloudEmailSource(SourceBinding(config={"agent_id": AGENT_ID}), mailbox=_Mailbox(burst))
        async with source:
            assert len([item async for item in source.iterate(page_size=1)]) == 3

    async def test_an_empty_page_is_unchanged(self, mailbox):
        mailbox.messages = []
        result = await DataDriver.loaded("cloud_email").traverse(_row(), _view())
        assert result.items == [] and result.unchanged is True


class TestBackward:
    @staticmethod
    def _dated(*seconds):
        return _Mailbox(
            [{**LIST_ITEM, "message_id": f"<h{n}@x>", "timestamp": f"2026-08-04T08:00:0{n}.000Z"} for n in seconds]
        )

    async def test_it_lists_one_page_older_than_the_bound_newest_first(self):
        fake = self._dated(1, 2, 3, 4, 5)
        source = CloudEmailSource(SourceBinding(config={"agent_id": AGENT_ID}), mailbox=fake)
        async with source:
            page = await source.fetch(None, page_size=2, narrow={"before": _at("2026-08-04T08:00:04.000Z")})
        assert [i.origin.key for i in page.items] == ["<h3@x>", "<h2@x>"]
        assert page.next_cursor is None and page.resume_cursor is None
        filters = fake.calls[0][2]
        assert filters["before"] == "2026-08-04T08:00:04.000Z" and "after" not in filters and "ascending" not in filters

    async def test_a_hub_that_reads_before_inclusively_cannot_leak_the_bound(self):
        fake = self._dated(1, 2)

        async def inclusive(agent_id, **filters):
            fake.calls.append(("list", agent_id, filters))
            return {"messages": sorted(fake.messages, key=lambda m: m["timestamp"], reverse=True)}

        fake.list_messages = inclusive
        source = CloudEmailSource(SourceBinding(config={"agent_id": AGENT_ID}), mailbox=fake)
        async with source:
            page = await source.fetch(None, narrow={"before": _at("2026-08-04T08:00:02.000Z")})
        assert [i.origin.key for i in page.items] == ["<h1@x>"]

    async def test_it_ignores_since_and_never_reads_the_forward_cursor(self):
        fake = self._dated(1, 2)
        source = CloudEmailSource(SourceBinding(config={"agent_id": AGENT_ID}), mailbox=fake)
        async with source:
            page = await source.fetch(
                None, narrow={"before": _at("2026-08-04T08:00:09.000Z"), "since": _at("2026-08-04T08:00:02.000Z")}
            )
        assert [i.origin.key for i in page.items] == ["<h2@x>", "<h1@x>"]


class TestTheAppMailbox:
    """The adapter over the real agent-mailbox driver: the hub seam is the only thing patched."""

    @staticmethod
    def _hub(monkeypatch, *, error=None, calls=None):
        async def fake_get(method, entity_type, entity_id=None, action=None, sub_path=None, *, params=None, **_):
            assert method == "GET", method
            if calls is not None:
                calls.append((entity_id, action, sub_path))
            if error is not None:
                raise error
            return {"messages": [LIST_ITEM], "count": 1} if sub_path == "messages" else {**LIST_ITEM, "text": FULL_TEXT}

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_get))

    async def test_it_lists_by_agent_and_hydrates_with_an_encoded_id(self, monkeypatch):
        calls: list = []
        self._hub(monkeypatch, calls=calls)
        await AppMailbox().list_messages(AGENT_ID, limit="25", ascending="true")
        await AppMailbox().get_message(AGENT_ID, "<abc@mail.example>")
        assert calls[0] == (AGENT_ID, "mailbox", "messages")
        assert calls[1][2] == "messages/%3Cabc%40mail.example%3E", "a Message-ID carries brackets and rides in the path"

    @pytest.mark.parametrize(
        "error,health",
        [
            (HubError(404, "agent has no mailbox"), SourceHealth.CONFIG_ERROR),
            (HubError(401, "unauthorized"), SourceHealth.CONFIG_ERROR),
            (HubError(0, "hub not configured"), SourceHealth.CONFIG_ERROR),
            (HubError(0, "connection reset"), SourceHealth.TRANSIENT_ERROR),
            (HubError(503, "agent mailbox capability is disabled"), SourceHealth.TRANSIENT_ERROR),
            (HubError(429, "slow down"), SourceHealth.TRANSIENT_ERROR),
        ],
    )
    async def test_a_hub_failure_maps_to_the_right_health(self, monkeypatch, error, health):
        self._hub(monkeypatch, error=error)
        with pytest.raises(Exception) as caught:
            await AppMailbox().list_messages(AGENT_ID, limit="25")
        assert classify(caught.value)[0] is health


class TestTheDigestGateHolds:
    async def test_re_delivering_the_same_message_writes_nothing(self, mailbox):
        row = _row()
        first = await ingest_items((await DataDriver.loaded("cloud_email").traverse(row, _view())).items)
        assert first.created == 1
        second = await ingest_items((await DataDriver.loaded("cloud_email").traverse(row, _view())).items)
        assert (second.unchanged, second.created, second.updated) == (1, 0, 0), "the mapping is not deterministic"


def test_a_source_stamped_under_the_retired_key_still_names_its_mailbox():
    """``inbox_typeid`` was ``mailbox_typeid`` before the agent's address became an AgentMailbox."""
    from flow_sdk.builtin.agent_mailbox import _mailbox_id_from

    config_cls = DataDriver.loaded("cloud_email").cls.Config
    stamped = "agent_mailbox-3f1c2a4b-5d6e-4f70-8a9b-0c1d2e3f4a5b"
    assert config_cls.lift({"agent_id": "a", "inbox_typeid": stamped}) == {"agent_id": "a", "mailbox_typeid": stamped}
    assert _mailbox_id_from({"inbox_typeid": stamped}) == "3f1c2a4b-5d6e-4f70-8a9b-0c1d2e3f4a5b"


async def test_the_double_serves_the_files_it_delivers():
    from flow_sdk.ingest.driver_registry import load_module

    Double = load_module(Path(__file__).parent, "matrix").Double  # as the matrix runner loads it
    with Double() as double:
        delivered = double.deliver(
            "The map.",
            sender="joe@example.com",
            files=[{"name": "map.png", "media_type": "image/png", "bytes": b"png"}],
        )
        async with CloudEmailSource(SourceBinding(config=dict(double.config)), mailbox=double.mailbox) as source:
            (item,) = (await source.fetch()).items
            (chart,) = item.data.attachments
            assert (chart.origin.key, chart.data.size) == (f"{delivered['external_id']}#att-0", 3)
            async with source.open(chart) as chunks:
                assert b"".join([c async for c in chunks]) == b"png"
