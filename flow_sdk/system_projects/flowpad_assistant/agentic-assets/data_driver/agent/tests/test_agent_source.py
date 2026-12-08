"""The ``agent`` data source over a scripted harness worker: the connector is the channel, the
worker records (a traversal returns no items), the receipt's high-water is the cursor, and a send
reports a draft, a recorded copy and a deliverable honestly."""
from __future__ import annotations

import functools
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.ingest.driver_runtime import SendStatus
from flow_sdk.ingest.health import SourceHealth, classify
from flow_sdk.ingest.testing import position
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.errors import Unsupported
from flow_sdk.sources.protocols import Messaging
from flow_sdk.sources.testing import Subject, checks_for

AgentSource = asset_module("agent").AgentSource

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


class _Worker:
    """A harness worker that answers what it is told and remembers every run."""

    def __init__(self, receipt=None, outcome=None):
        self.receipt = receipt if receipt is not None else {"count": 2, "high_water": "2026-09-01T10:00:00+00:00"}
        self.outcome = outcome if outcome is not None else {"external_id": "m-1", "drafted": False, "recorded": True, "artifact_id": "art-1"}
        self.fetches, self.sends = [], []

    async def fetch(self, **run):
        self.fetches.append(run)
        return dict(self.receipt)

    async def send(self, **run):
        self.sends.append(run)
        return dict(self.outcome)


@pytest.fixture
def worker(monkeypatch):
    fake = _Worker()
    monkeypatch.setattr(AgentSource, "build", classmethod(lambda cls, binding: cls(binding, worker=fake)))
    return fake


def _row(**config):
    return SimpleNamespace(id="ds-agent", provider="agent", name="Gmail via agent", account_key="", account_identities=[],
                           config={"connector": "gmail", "harness": "claude", **config})


def _view(prior=None, *, cursor=None):
    return position(prior, cursor=cursor, window_start=None)


@pytest.mark.parametrize("check", [c for c in checks_for(AgentSource) if c.requires is not Messaging], ids=str)
async def test_conformance_beyond_messaging(check):
    """The harness transport's addressing is a thread plus an address, pinned by its own send tests
    below; every other clause the kit checks, it passes."""
    binding = SourceBinding(source_id="ds-agent", config={"connector": "gmail"})
    await check.run(Subject(source=lambda: AgentSource(binding, worker=_Worker())))


def test_the_connector_is_the_channel():
    assert DataDriver.loaded("agent").channel_for(_row()) == "gmail"
    assert DataDriver.loaded("agent").channel_for(_row(connector="slack")) == "slack"


async def test_the_worker_records_so_a_traversal_returns_no_items(worker):
    result = await DataDriver.loaded("agent").traverse(_row(), _view())
    assert result.items == [] and result.cursor == AgentSource.resume_after("2026-09-01T10:00:00+00:00")
    assert worker.fetches[0]["mailbox"] == "INBOX" and worker.fetches[0]["since"] == ""


async def test_the_receipts_high_water_is_the_next_runs_floor(worker):
    first = await DataDriver.loaded("agent").traverse(_row(), _view())
    await DataDriver.loaded("agent").traverse(_row(), _view(first))
    assert worker.fetches[1]["since"] == "2026-09-01T10:00:00+00:00"


async def test_a_named_mailbox_is_the_one_walked(worker):
    await DataDriver.loaded("agent").traverse(_row(mailbox="SENT"), _view())
    assert worker.fetches[0]["mailbox"] == "SENT"


async def test_a_channel_connector_has_no_default_mailbox(worker):
    await DataDriver.loaded("agent").traverse(_row(connector="slack", mailbox="C0123ABCD"), _view())
    assert worker.fetches[0]["mailbox"] == "C0123ABCD"
    with pytest.raises(Exception) as caught:
        await DataDriver.loaded("agent").traverse(_row(connector="slack"), _view())
    assert classify(caught.value)[0] is SourceHealth.CONFIG_ERROR
    assert worker.fetches[1:] == [], "a slack source with no channel never launches a worker"


def test_a_stored_list_of_mailboxes_splits_into_one_source_per_mailbox():
    parts = AgentSource.Config.split({"connector": "gmail", "harness": "claude", "segments": ["INBOX", "SENT"]})
    assert parts == [
        ("INBOX", {"connector": "gmail", "harness": "claude", "mailbox": "INBOX"}),
        ("SENT", {"connector": "gmail", "harness": "claude", "mailbox": "SENT"}),
    ]
    assert AgentSource.Config.split({"connector": "gmail", "harness": "claude", "mailbox": "INBOX"}) is None


async def test_the_items_origin_joins_the_mailbox():
    source = AgentSource(SourceBinding(source_id="ds-agent", config={"connector": "gmail", "mailbox": "SENT"}), worker=_Worker())
    assert source.query().conversation == source.origin("SENT", "SENT")


@pytest.mark.parametrize("reported,health", [
    ("no_connector", SourceHealth.CONFIG_ERROR), ("no_browser", SourceHealth.TRANSIENT_ERROR),
    ("signed_out", SourceHealth.CONFIG_ERROR), ("imap_hiccup", SourceHealth.TRANSIENT_ERROR),
])
async def test_a_reported_error_classifies_by_what_fixes_it(worker, reported, health):
    worker.receipt = {"error": reported}
    with pytest.raises(Exception) as caught:
        await DataDriver.loaded("agent").traverse(_row(), _view())
    assert classify(caught.value)[0] is health


async def test_a_send_carries_the_thread_the_address_and_the_local_conversation(worker):
    out = await DataDriver.loaded("agent").send(_row(), thread_key="t-1", to="a@b.c", text="hi", subject="Re: x", conversation_id="conv-1")
    run = worker.sends[0]
    assert (run["thread_key"], run["to"], run["subject"], run["conversation_id"], run["channel"]) == ("t-1", "a@b.c", "Re: x", "conv-1", "gmail")
    assert (out.external_id, out.status, out.recorded, out.artifact_id) == ("m-1", SendStatus.SENT, True, "art-1")


async def test_a_draft_is_reported_as_a_draft_and_never_recorded(worker):
    worker.outcome = {"external_id": "r-1", "drafted": True, "recorded": False, "artifact_id": ""}
    out = await DataDriver.loaded("agent").send(_row(), thread_key="t-1", to="a@b.c", text="hi")
    assert (out.drafted, out.external_id, out.recorded) == (True, "r-1", False)


async def test_a_reply_by_message_is_declared_unsupported():
    source = AgentSource(SourceBinding(config={"connector": "gmail"}), worker=_Worker())
    async with source:
        with pytest.raises(Unsupported):
            await source.reply(source.origin("m-1", "INBOX"), None)  # type: ignore[arg-type]


# ── a connector read through a browser ───────────────────────────────────────

#: A browser of the person's own, by its id — the only thing a source's ``browser`` holds.
BROWSER = "chrome:Profile 2"


@pytest.mark.parametrize("connector,mailbox", [("linkedin", "inbox"), ("whatsapp", "chats"), ("telegram", "chats")])
async def test_a_browser_connector_names_its_browser_and_parks_without_one(worker, connector, mailbox):
    await DataDriver.loaded("agent").traverse(_row(connector=connector, browser=BROWSER), _view())
    assert worker.fetches[0]["mailbox"] == mailbox and worker.fetches[0]["config"]["browser"] == BROWSER
    # None named, a driver's name, and Flowpad's internal browser (a source saved before a
    # browser had to be one this computer lists) all park the source.
    for config in ({}, {"browser": "chrome_debug"}, {"browser": "chrome:agent-default"}):
        with pytest.raises(Exception) as caught:
            await DataDriver.loaded("agent").traverse(_row(connector=connector, **config), _view())
        assert classify(caught.value)[0] is SourceHealth.CONFIG_ERROR
    assert len(worker.fetches) == 1, "a browser source with no browser never launches a worker"


async def test_a_read_only_connector_refuses_a_send_before_any_worker(worker):
    with pytest.raises(ValueError, match="read only"):
        await DataDriver.loaded("agent").send(_row(connector="whatsapp", browser=BROWSER), thread_key="972541234567", to="", text="hi")
    assert worker.sends == []


async def test_telegram_web_sends_into_the_chat_its_reader_keyed(worker):
    await DataDriver.loaded("agent").send(_row(connector="telegram", browser=BROWSER), thread_key="123456789", to="", text="hi")
    assert (worker.sends[0]["thread_key"], worker.sends[0]["channel"]) == ("123456789", "telegram")


def test_a_send_a_person_must_fix_is_reported_as_not_authenticated():
    transport = asset_module("agent", "transport")
    with pytest.raises(transport.LaunchError) as caught:
        transport.send_result_from({"sent": False, "error": "signed_out"})
    assert caught.value.code is transport.LaunchErrorCode.NOT_AUTHENTICATED


def test_only_a_browser_connector_names_a_browser():
    source = asset_module("agent")
    assert source.browser_of({"connector": "linkedin", "browser": BROWSER}) == BROWSER
    assert source.browser_of({"connector": "linkedin", "browser": "chrome.extension.name.Profile 1"}) == "chrome:Profile 1", "a source saved with the old kind id"
    assert source.browser_of({"connector": "gmail", "browser": BROWSER}) == ""
    assert asset_module("agent", "transport").browser_ask(BROWSER) == {"browser": BROWSER, "browser_source": "launch"}, \
        "the launch names the browser, so the selected one never replaces it"


async def test_a_browser_picked_in_the_form_is_stored_and_read_by_its_id(worker):
    picked = {"id": BROWSER, "name": "Work"}
    assert AgentSource.Config.validated({"connector": "telegram", "browser": picked})
    await DataDriver.loaded("agent").traverse(_row(connector="telegram", browser=picked), _view())
    assert asset_module("agent").browser_of(worker.fetches[0]["config"]) == BROWSER


def test_a_page_message_keeps_its_identity_across_reads_and_twins_stay_apart():
    page_batch = asset_module("agent", "page_batch")
    build = functools.partial(page_batch.items, source="ds", provider="linkedin", kind="content.message.chat")
    said = {"conversation": "2-abc==", "sender": "Dana Levi", "date": "2026-11-20", "time": "11:55 PM", "text": "שלום"}
    first = build([said, said])
    again = build([said, said, {**said, "time": "11:56 PM"}])
    assert [i["external_id"] for i in first] == [i["external_id"] for i in again[:2]]
    assert len({i["external_id"] for i in again}) == 3 and first[0]["thread_key"] == "2-abc=="
    assert page_batch.minute_utc("2026-11-20", "23:55") == page_batch.minute_utc("2026-11-20", "11:55 pm")


def test_a_page_message_names_our_own_words_the_wordless_and_the_respaced():
    page_batch = asset_module("agent", "page_batch")
    build = functools.partial(page_batch.items, source="ds", provider="linkedin", kind="content.message.chat")
    said = {"conversation": "2-abc==", "sender": "Dana Levi", "date": "2026-11-20", "time": "11:55 PM", "text": "שלום"}
    ours = build([{**said, "mine": True}, said], account="me-key")
    assert [i["author_external_id"] for i in ours] == ["me-key", "Dana Levi"]
    spaced = build([{**said, "text": "a\n\n\n\n b"}, {**said, "text": "a\n\nb"}])
    assert build([{**said, "text": ""}])[0]["body"] == page_batch.NO_TEXT
    assert spaced[0]["external_id"].rsplit(":", 1)[0] == spaced[1]["external_id"].rsplit(":", 1)[0] and spaced[0]["body"] == "a\n\n b"


def test_media_a_worker_saved_moves_into_the_sources_folder_under_the_messages_name(tmp_path):
    page_batch = asset_module("agent", "page_batch")
    saved = tmp_path / "Downloads" / "li-3f9a.MP4"
    saved.parent.mkdir()
    saved.write_bytes(b"video")
    said = {"conversation": "2-abc==", "sender": "Dana Levi", "date": "2026-11-20", "time": "11:55 PM", "text": "", "files": [str(saved)]}
    build = functools.partial(page_batch.items, source="ds", provider="linkedin", kind="content.message.chat", media=str(tmp_path / "files"))
    first, again = build([said])[0], build([said])[0]  # the second read finds nothing in Downloads
    assert first["files"] == again["files"] and Path(first["files"][0]).read_bytes() == b"video"
    assert Path(first["files"][0]).suffix == ".mp4" and not saved.exists()
