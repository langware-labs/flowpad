"""The ``agent`` data source over a scripted harness worker: the connector is the channel, the
worker reads and the engine saves (a traversal returns the worker's batch), the receipt's high-water
is the cursor, a send reports a draft and hands its copy to the engine, and a stopped run ends its worker."""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import json
from datetime import datetime, timedelta, timezone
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
from flow_sdk.sources.values.items import EmailMessageData, MessageItem
from flow_sdk.transcript_analyzer import EntryKind

AgentSource = asset_module("agent").AgentSource

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


class _Worker:
    """A harness worker that answers what it is told and remembers every run."""

    def __init__(self, receipt=None, outcome=None):
        self.receipt = receipt if receipt is not None else {"high_water": "2026-09-01T10:00:00+00:00", "items": []}
        self.outcome = outcome if outcome is not None else {"external_id": "m-1", "drafted": False, "item": None}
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
    return SimpleNamespace(
        id="ds-agent",
        provider="agent",
        name="Gmail via agent",
        account_key="",
        account_identities=[],
        config={"connector": "gmail", "harness": "claude", **config},
    )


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


async def test_the_workers_batch_is_the_pages_items(worker):
    probe = AgentSource(SourceBinding(source_id="ds-agent", config={"connector": "gmail"}), worker=_Worker())
    said = EmailMessageData(text="hi", subject="Hello", sent_at=datetime(2026, 9, 1, 10, tzinfo=timezone.utc))
    worker.receipt = {"high_water": "", "items": [MessageItem(origin=probe.origin("m-1", "INBOX"), data=said)]}
    result = await DataDriver.loaded("agent").traverse(_row(), _view())
    assert [item.external_id for item in result.items] == ["m-1"]
    assert result.cursor == AgentSource.resume_after("2026-09-01T10:00:00+00:00"), "no high-water: the newest message's"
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
    source = AgentSource(
        SourceBinding(source_id="ds-agent", config={"connector": "gmail", "mailbox": "SENT"}), worker=_Worker()
    )
    assert source.query().conversation == source.origin("SENT", "SENT")


@pytest.mark.parametrize(
    "reported,health",
    [
        ("no_connector", SourceHealth.CONFIG_ERROR),
        ("no_browser", SourceHealth.TRANSIENT_ERROR),
        ("signed_out", SourceHealth.CONFIG_ERROR),
        ("imap_hiccup", SourceHealth.TRANSIENT_ERROR),
    ],
)
async def test_a_reported_error_classifies_by_what_fixes_it(worker, reported, health):
    worker.receipt = {"error": reported}
    with pytest.raises(Exception) as caught:
        await DataDriver.loaded("agent").traverse(_row(), _view())
    assert classify(caught.value)[0] is health


async def test_a_send_carries_the_thread_the_address_and_the_local_conversation(worker):
    out = await DataDriver.loaded("agent").send(
        _row(), thread_key="t-1", to="a@b.c", text="hi", subject="Re: x", conversation_id="conv-1"
    )
    run = worker.sends[0]
    assert (run["thread_key"], run["to"], run["subject"], run["conversation_id"], run["channel"]) == (
        "t-1",
        "a@b.c",
        "Re: x",
        "conv-1",
        "gmail",
    )
    assert (out.external_id, out.status) == ("m-1", SendStatus.SENT)


async def test_a_slack_reply_goes_to_the_channel_not_to_the_author(worker):
    """Found live: the reply was addressed to the author, and Slack made it a private message."""
    driver, slack = DataDriver.loaded("agent"), _row(connector="slack", mailbox="C0123ABCD")
    said = SimpleNamespace(
        author_external_id="U0456EFGH",
        origin_namespace="me@x.com",
        thread_key="1725000000.000100",
        external_id="1725000000.000200",
        name="",
    )
    reply = driver.outbound_spec(slack).reply_to(said, body="hi")
    assert (reply.to, reply.thread_key) == (["C0123ABCD"], "1725000000.000100")
    assert driver.outbound_spec(_row()).reply_to(said, body="hi").to == ["U0456EFGH"], "an email answers its author"
    # An address somebody chose is kept, thread or not: a private chat started here never moves to the channel.
    await driver.send(slack, thread_key="1725000000.000300", to="U0456EFGH", text="hi")
    assert worker.sends[0]["to"] == "U0456EFGH"


async def test_a_draft_is_reported_as_a_draft_and_never_recorded(worker):
    worker.outcome = {"external_id": "r-1", "drafted": True, "item": None}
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


@pytest.fixture
def selected(monkeypatch):
    """The browser selected on this computer — what a channel on Default reads through."""
    state = SimpleNamespace(browser=BROWSER)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.selected_browser", lambda: state.browser)
    monkeypatch.setattr(
        "flow_sdk.builtin.agentic_process.browser_choice.machine_view", lambda **_: []
    )  # never this computer's own list
    return state


@pytest.mark.parametrize("connector,mailbox", [("linkedin", "inbox"), ("whatsapp", "chats"), ("telegram", "chats")])
async def test_a_browser_connector_reads_its_pinned_browser_or_the_default(
    worker, selected, stamps, connector, mailbox
):
    worker.receipt = {**worker.receipt, "account": NUMBER}  # a phone channel's read names its number
    await DataDriver.loaded("agent").traverse(_row(connector=connector, browser="chrome:Work"), _view())
    assert worker.fetches[0]["mailbox"] == mailbox and worker.fetches[0]["config"]["browser"] == "chrome:Work"
    of = asset_module("agent").browser_of
    # Default, empty, and an old driver name with no single browser of its own all follow the selected one.
    for value in ("default", "", "chrome_debug"):
        assert of({"connector": connector, "browser": value}) == BROWSER
    selected.browser = ""
    with pytest.raises(Exception) as caught:
        await DataDriver.loaded("agent").traverse(_row(connector=connector, browser="default"), _view())
    assert classify(caught.value)[1] == "browser_not_selected"
    assert len(worker.fetches) == 1, "a channel with no browser never launches a worker"


@pytest.mark.parametrize(
    "reason,code",
    [
        ("not_on_this_computer", "browser_not_found"),
        ("setup_required", "browser_setup_required"),
        ("worker_cannot_use", "browser_worker_cannot_use"),
        ("nothing_selected", "browser_not_selected"),
    ],
)
async def test_a_session_without_its_browser_is_refused_by_why(monkeypatch, reason, code):
    got = SimpleNamespace(browser="", asked="chrome:Work", name="Work", reason=reason, source="launch")

    async def resolve_for(_proc):
        return got

    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.resolve_for", resolve_for)
    with pytest.raises(Exception) as caught:
        await asset_module("agent", "transport").require_browser(object(), "chrome:Work")
    assert classify(caught.value)[1] == code


async def test_two_channels_of_one_service_never_share_a_browser(monkeypatch, selected):
    rows = [
        SimpleNamespace(
            id="old",
            name="LinkedIn (work)",
            status="active",
            created_date="2026-01-01",
            config={"connector": "linkedin", "browser": "default"},
        ),
        SimpleNamespace(
            id="new",
            name="LinkedIn (me)",
            status="active",
            created_date="2026-02-01",
            config={"connector": "linkedin", "browser": "default"},
        ),
    ]

    async def get_all(_filter):
        return rows

    monkeypatch.setattr("flow_sdk.builtin.data_source.DataSource.get_all", get_all)
    refuse = asset_module("agent", "transport").refuse_shared
    machine = asset_module("agent").MachineBrowsers(selected=BROWSER)
    await refuse("old", rows[0].config, BROWSER, machine)  # the older one keeps it
    with pytest.raises(Exception) as caught:
        await refuse("new", rows[1].config, BROWSER, machine)
    rows[1].config = {"connector": "linkedin", "browser": BROWSER}  # pinned to it: it keeps it, older or not
    await refuse("new", rows[1].config, BROWSER, machine)
    assert classify(caught.value)[1] == "browser_shared"


async def test_a_refused_browser_keeps_its_code_through_the_run(harness, monkeypatch):
    async def shared(*_a):
        raise asset_module("agent", "transport").BrowserRefused("taken", code="browser_shared")

    monkeypatch.setattr(asset_module("agent", "transport"), "refuse_shared", shared)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.selected_browser", lambda: BROWSER)
    with pytest.raises(Exception) as caught:
        await (
            asset_module("agent", "transport")
            .HarnessWorker()
            .fetch(source_id="ds-agent", name="LinkedIn", config={"connector": "linkedin"}, mailbox="inbox", since="")
        )
    assert classify(caught.value)[1] == "browser_shared" and not harness.made


async def test_a_read_signed_in_as_another_account_is_refused(worker, selected):
    worker.receipt = {"error": "account_changed", "account": "Someone Else"}
    with pytest.raises(Exception) as caught:
        await DataDriver.loaded("agent").traverse(_row(connector="linkedin"), _view())
    assert classify(caught.value)[1] == "account_changed"


async def test_a_read_only_connector_refuses_a_send_before_any_worker(worker, monkeypatch):
    """A connector whose profile names no send persona; every shipped one now sends, so one is made read only here."""
    profiles = asset_module("agent").CONNECTOR_PROFILES
    monkeypatch.setitem(
        profiles, "whatsapp", dataclasses.replace(profiles["whatsapp"], send_agent="", send_subagent="")
    )
    with pytest.raises(ValueError, match="read only"):
        await DataDriver.loaded("agent").send(
            _row(connector="whatsapp", browser=BROWSER), thread_key="972541234567", to="", text="hi"
        )
    assert worker.sends == []


async def test_telegram_web_sends_into_the_chat_its_reader_keyed(worker):
    await DataDriver.loaded("agent").send(
        _row(connector="telegram", browser=BROWSER), thread_key="123456789", to="", text="hi"
    )
    assert (worker.sends[0]["thread_key"], worker.sends[0]["channel"]) == ("123456789", "telegram")


def test_a_send_a_person_must_fix_is_reported_as_not_authenticated():
    transport = asset_module("agent", "transport")
    with pytest.raises(transport.LaunchError) as caught:
        transport.send_result_from({"sent": False, "error": "signed_out"})
    assert caught.value.code is transport.LaunchErrorCode.NOT_AUTHENTICATED


def test_only_a_browser_connector_names_a_browser():
    source = asset_module("agent")
    assert source.browser_of({"connector": "linkedin", "browser": BROWSER}) == BROWSER
    assert (
        source.browser_of({"connector": "linkedin", "browser": "chrome.extension.name.Profile 1"}) == "chrome:Profile 1"
    ), "a source saved with the old kind id"
    assert source.browser_of({"connector": "gmail", "browser": BROWSER}) == ""
    transport = asset_module("agent", "transport")
    assert transport.browser_ask(BROWSER) == {"browser": BROWSER, "browser_source": "launch"}, (
        "a pinned browser is the launch's"
    )
    assert transport.browser_ask("") == {}, "Default names none: the session rule gives the selected one"


def test_a_connector_gets_the_floor_in_epoch_seconds_and_a_page_on_its_own_clock():
    """A reader left to convert the floor itself was hours off, and its search began on the wrong day."""
    transport, source = asset_module("agent", "transport"), SimpleNamespace(id="ds-1", account="")

    def told(connector):
        return transport.fetch_instruction(
            source, {"connector": connector}, "receipt", "batch", mailbox="C1", since="2026-12-26T09:13:44.537329+00:00"
        )

    assert "- the floor in epoch seconds: `1798276424.537329`" in told("slack")
    assert "epoch seconds: `" not in told("telegram") and "on the page's clock" in told("telegram")


async def test_a_browser_picked_in_the_form_is_stored_and_read_by_its_id(worker):
    picked = {"id": BROWSER, "name": "Work"}
    assert AgentSource.Config.validated({"connector": "telegram", "browser": picked})
    await DataDriver.loaded("agent").traverse(_row(connector="telegram", browser=picked), _view())
    assert asset_module("agent").browser_of(worker.fetches[0]["config"]) == BROWSER


def test_a_page_message_keeps_its_identity_across_reads_and_twins_stay_apart():
    page_batch = asset_module("agent", "page_batch")
    build = functools.partial(page_batch.items, source="ds", provider="linkedin", kind="content.message.chat")
    said = {
        "conversation": "2-abc==",
        "sender": "Dana Levi",
        "mine": False,
        "date": "2026-11-20",
        "time": "11:55 PM",
        "text": "שלום",
    }
    first = build([said, said])
    again = build([said, said, {**said, "time": "11:56 PM"}])
    assert [i["external_id"] for i in first] == [i["external_id"] for i in again[:2]]
    assert len({i["external_id"] for i in again}) == 3 and first[0]["thread_key"] == "2-abc=="
    assert page_batch.minute_utc("2026-11-20", "23:55") == page_batch.minute_utc("2026-11-20", "11:55 pm")


def test_a_page_message_names_our_own_words_the_wordless_and_the_respaced():
    page_batch = asset_module("agent", "page_batch")
    build = functools.partial(page_batch.items, source="ds", provider="linkedin", kind="content.message.chat")
    said = {
        "conversation": "2-abc==",
        "sender": "Dana Levi",
        "mine": False,
        "date": "2026-11-20",
        "time": "11:55 PM",
        "text": "שלום",
    }
    ours = build([{**said, "mine": True}, said], account="me-key")
    assert [i["author_external_id"] for i in ours] == ["me-key", "Dana Levi"]
    with pytest.raises(
        SystemExit, match="who wrote 'שלום'"
    ):  # found live: our reply, unmarked, was stored again as the contact's
        build([{name: value for name, value in said.items() if name != "mine"}])
    spaced = build([{**said, "text": "a\n\n\n\n b"}, {**said, "text": "a\n\nb"}])
    assert build([{**said, "text": ""}])[0]["body"] == page_batch.NO_TEXT
    assert (
        spaced[0]["external_id"].rsplit(":", 1)[0] == spaced[1]["external_id"].rsplit(":", 1)[0]
        and spaced[0]["body"] == "a\n\n b"
    )


def test_media_a_worker_saved_moves_into_the_sources_folder_under_the_messages_name(tmp_path):
    page_batch = asset_module("agent", "page_batch")
    saved = tmp_path / "Downloads" / "li-3f9a.MP4"
    saved.parent.mkdir()
    saved.write_bytes(b"video")
    said = {
        "conversation": "2-abc==",
        "sender": "Dana Levi",
        "mine": False,
        "date": "2026-11-20",
        "time": "11:55 PM",
        "text": "",
        "files": [str(saved)],
    }
    build = functools.partial(
        page_batch.items, source="ds", provider="linkedin", kind="content.message.chat", media=str(tmp_path / "files")
    )
    first, again = build([said])[0], build([said])[0]  # the second read finds nothing in Downloads
    assert first["files"] == again["files"] and Path(first["files"][0]).read_bytes() == b"video"
    assert Path(first["files"][0]).suffix == ".mp4" and not saved.exists()


# ── the run: its batch, and its worker's end ────────────────────────────────


class _Proc:
    """An agentic process as the transport drives it; ``wait`` writes what a worker would, or hangs."""

    def __init__(self, base: Path, *, receipt=None, batch=None, answers=()):
        self.id, self.base, self.receipt, self.batch, self.exited = "proc-1", base, receipt, batch, False
        self.answers = answers
        self.instruction_content = ""

    async def save(self):
        pass

    async def send_turn(self, instruction):
        return SimpleNamespace(ok=True, detail="")

    async def wait(self):
        if self.receipt is None:
            await asyncio.Event().wait()  # a worker that never finishes
        out = self.base / "output"
        (out / "ingested.json").write_text(json.dumps(self.receipt))
        if self.batch is not None:
            (out / "batch.json").write_text(json.dumps(self.batch))

    def _load_transcript(self):
        return SimpleNamespace(
            entries=[SimpleNamespace(kind=EntryKind.TOOL_RESULT, tool_output=answer) for answer in self.answers]
        )

    async def exit(self):
        self.exited = True


@pytest.fixture
def harness(monkeypatch, tmp_path):
    """The real transport over a scripted process: its deployment, its folder, a launchable harness."""
    transport = asset_module("agent", "transport")
    made: list[_Proc] = []
    state = SimpleNamespace(receipt=None, batch=None, answers=(), made=made)

    async def create_process(_prompt, **_options):
        made.append(_Proc(tmp_path, receipt=state.receipt, batch=state.batch, answers=state.answers))
        return made[-1]

    async def deployment(_name):
        return SimpleNamespace(create_process=create_process)

    async def launchable(_harness):
        return None

    monkeypatch.setattr("flow_sdk.builtin.agent_registry.get_agent_local_deployment", deployment)
    monkeypatch.setattr("flow_sdk.graph_workflow_manager.manager.execution_base", lambda proc: proc.base)
    monkeypatch.setattr(transport, "ensure_launchable", launchable)
    return state


async def _fetch():
    return (
        await asset_module("agent", "transport")
        .HarnessWorker()
        .fetch(source_id="ds-agent", name="LinkedIn", config={"connector": "gmail"}, mailbox="INBOX", since="")
    )


async def test_a_finished_run_hands_back_its_batch_and_its_worker_ends(harness):
    row = {
        "provider": "gmail",
        "kind": "content.message.email",
        "external_id": "<m-1@x>",
        "name": "Hello",
        "body": "hi",
        "occurred_at": "2026-09-01T10:00:00+00:00",
        "author_display": "Dana",
        "author_external_id": "dana@x",
    }
    harness.receipt, harness.batch = {"high_water": "2026-09-01T10:00:00+00:00", "error": None}, [row]
    receipt = await _fetch()
    assert [item.origin.key for item in receipt["items"]] == ["<m-1@x>"]
    assert harness.made[0].exited


async def test_a_mail_is_stored_whole_as_the_connector_returned_it(harness):
    """The worker writes ids; the rest comes from the connector's answers, spacing and all, whether it opened one
    message or a thread, and however late a search repeats it. A mail whose opened answer was cut keeps the
    search's first lines, and one in no answer is what the worker wrote."""

    def mail(key, **more):
        return {
            "id": key,
            "threadId": "t-1",
            "subject": "Re: “Hi”",
            "sender": "dana@x",
            "date": "2026-09-01T10:00:00Z",
            "addressDisplayNames": [{"displayName": "Dana", "emailAddress": "dana@x"}],
            **more,
        }

    full = {"m-1": "Fixed.\n\n    - indented\n" + "long " * 200, "m-2": "The second, whole."}
    typed = {
        "provider": "gmail",
        "kind": "content.message.email",
        "external_id": "m-4",
        "name": "Hello",
        "body": "typed",
        "occurred_at": "2026-09-01T10:00:00+00:00",
        "author_external_id": "dana@x",
    }
    harness.receipt = {"high_water": "2026-09-01T10:00:00+00:00", "error": None}
    harness.batch = [{"external_id": "m-1"}, {"external_id": "m-2"}, {"external_id": "m-3"}, typed]
    harness.answers = (
        json.dumps(mail("m-1", plaintextBody=full["m-1"])),
        json.dumps({"id": "t-1", "messages": [mail("m-2", plaintextBody=full["m-2"])]}),
        '{"id": "m-3", "plaintextBody": "cut in the mid',
        json.dumps(
            {
                "threads": [
                    {
                        "id": "t-1",
                        "messages": [mail(key, snippet="&quot;first&quot; lines") for key in ("m-1", "m-2", "m-3")],
                    }
                ]
            }
        ),
    )
    items = {item.origin.key: item.data for item in (await _fetch())["items"]}
    assert {key: data.text for key, data in items.items()} == {**full, "m-3": '"first" lines', "m-4": "typed"}
    assert (items["m-1"].subject, items["m-1"].conversation.key, items["m-1"].sent_at) == (
        "Re: “Hi”",
        "t-1",
        datetime(2026, 9, 1, 10, tzinfo=timezone.utc),
    )
    assert (items["m-1"].sender.address, items["m-1"].sender.name) == ("dana@x", "Dana")


async def test_a_stopped_run_ends_its_worker(harness):
    task = asyncio.ensure_future(_fetch())
    while not harness.made:
        await asyncio.sleep(0.005)
    task.cancel()  # the engine's stop: its limit, or a person
    with pytest.raises(asyncio.CancelledError):
        await task
    assert harness.made[0].exited


# ── a channel whose account is a phone number ────────────────────────────────

NUMBER = "972501234567"


@pytest.fixture
def stamps(monkeypatch):
    """The row's identity, stamped in memory; no other source exists unless a test names one."""
    others: list = []

    async def stamp(row, *, account_key, identities):
        row.account_key, row.account_identities = account_key, identities

    async def get_all(_cls, _where=None):
        return others

    async def owner(_row):
        return "user-1"

    monkeypatch.setattr("flow_sdk.ingest.driver_runtime.stamp_identity", stamp)
    monkeypatch.setattr("flow_sdk.builtin.data_source.DataSource.get_all", classmethod(get_all))
    monkeypatch.setattr("flow_sdk.stream_inbox.projection.owner_of", owner)
    return others


async def _read(row):
    """One read as the engine runs it: who the row reads as is checked from its start (``identify``)."""
    await DataDriver.loaded("agent").identify(row)
    return await DataDriver.loaded("agent").traverse(row, _view())


def _whatsapp(identities=(), **more):
    row = _row(connector="whatsapp", browser=BROWSER)
    row.account_key, row.account_identities, row.name, row.status, row.created_date = (
        "whatsapp",
        list(identities),
        "WhatsApp Web",
        "active",
        "2026-12-13",
    )
    for key, value in more.items():
        setattr(row, key, value)
    return row


async def test_a_slack_channel_is_one_account_however_the_reader_names_it(worker, stamps):
    """Found live: one member named three ways in three reads, and every message of the channel stored again."""
    row = _row(connector="slack", mailbox="C1")
    for named in ("dana@acme.com (U0456EFGH)", "U0456EFGH", "Dana Levi (U0456EFGH)"):
        worker.receipt = {"high_water": "", "account": named, "items": []}
        await _read(row)
    assert (row.account_key, row.account_identities) == ("dana@acme.com", ["dana@acme.com", "U0456EFGH"])
    assert worker.fetches[-1]["reads"] == "U0456EFGH"

    stamped_before = _row(connector="slack", mailbox="C1")
    stamped_before.account_key, stamped_before.account_identities = "dana@acme.com", ["dana@acme.com"]
    worker.receipt["account"] = "dana@acme.com (U0456EFGH)"
    await _read(stamped_before)  # stamped by its address alone: still its own account

    worker.receipt["account"] = "Dana Levi"  # no id: the read is used, and says nothing about whose it is
    await _read(row)
    assert row.account_identities == ["dana@acme.com", "U0456EFGH"]
    worker.receipt["account"] = "Dana Levi (U0999ZZZZ)"
    with pytest.raises(Exception) as caught:
        await _read(row)
    assert classify(caught.value)[1] == "account_changed"


async def test_a_phone_channel_is_stamped_with_its_number_however_the_page_prints_it(worker, selected, stamps):
    row = _whatsapp()
    stamps.append(row)
    worker.receipt = {"high_water": "", "account": "+972 50-123-4567", "items": []}
    await _read(row)
    assert (row.account_key, row.account_identities) == ("whatsapp", [NUMBER]), "the key scopes ingested ids: it stays"
    assert worker.fetches[0]["reads"] == "", "the connector's name is nobody's account"

    worker.receipt = {"high_water": "", "account": NUMBER, "items": []}
    await _read(row)  # the same account, printed another way
    assert worker.fetches[1]["reads"] == NUMBER and worker.fetches[1]["account"] == "whatsapp"


@pytest.mark.parametrize("named", ["Eran", "You", "", "12345"])
async def test_a_phone_channel_named_by_anything_but_its_number_is_retried_never_parked(
    worker, selected, stamps, named
):
    """What parked prod: the same account named "Eran" on one read and by its number on the next."""
    row = _whatsapp([NUMBER])
    stamps.append(row)
    for receipt in (
        {"high_water": "", "account": named, "items": []},
        {"error": "account_changed", "account": named},
        {"error": "no_account"},
    ):
        worker.receipt = receipt
        with pytest.raises(Exception) as caught:
            await _read(row)
        assert classify(caught.value)[0] is SourceHealth.TRANSIENT_ERROR, receipt
    assert row.account_identities == [NUMBER]


async def test_a_phone_channel_signed_in_to_another_number_is_refused(worker, selected, stamps):
    row = _whatsapp([NUMBER])
    stamps.append(row)
    for receipt in (
        {"high_water": "", "account": "972541234567", "items": []},
        {"error": "account_changed", "account": "+972 54-123-4567"},
    ):
        worker.receipt = receipt
        with pytest.raises(Exception) as caught:
            await _read(row)
        assert (
            classify(caught.value)[1] == "account_changed"
            and "972541234567" in str(caught.value)
            and NUMBER in str(caught.value)
        )


async def test_a_second_channel_on_the_same_number_is_refused(worker, selected, stamps):
    first = _whatsapp([NUMBER])
    second = _whatsapp(id="ds-second", name="WhatsApp again", created_date="2026-12-20")
    stamps.extend([first, second])
    worker.receipt = {"high_water": "", "account": NUMBER, "items": []}

    with pytest.raises(Exception) as caught:
        await _read(second)
    assert classify(caught.value)[1] == "account_shared" and "WhatsApp Web" in str(caught.value)
    assert second.account_identities == [], "refused before the number is its own"

    await _read(first)  # the first keeps reading
    second.account_identities = [NUMBER]  # two channels stamped before the rule existed: the oldest keeps it
    await _read(first)
    with pytest.raises(Exception) as caught:
        await _read(second)
    assert classify(caught.value)[1] == "account_shared"

    first.status = "disabled"  # a paused channel reads nothing: the number is free
    await _read(second)


async def test_a_channel_named_by_its_page_keeps_the_name(worker, selected, stamps):
    row = _row(connector="linkedin", browser=BROWSER)
    stamps.append(row)
    worker.receipt = {"high_water": "", "account": "Dana Levi", "items": []}
    await _read(row)
    assert (row.account_key, row.account_identities) == ("Dana Levi", ["Dana Levi"])
    await _read(row)
    assert worker.fetches[1]["reads"] == "Dana Levi"


def test_the_reader_is_told_the_number_the_channel_reads():
    transport = asset_module("agent", "transport")
    told = "\n".join(transport.account_lines(SimpleNamespace(account="whatsapp", reads=NUMBER)))
    assert f"this channel reads `{NUMBER}`" in told and "`whatsapp`" not in told
    assert "this channel reads" not in "\n".join(transport.account_lines(SimpleNamespace(account="whatsapp", reads="")))
    assert "this channel reads `me@x.io`" in "\n".join(transport.account_lines(SimpleNamespace(account="me@x.io")))


def test_our_own_messages_are_addressed_to_the_chats_contact():
    """What hid a chat from a search by name: every message in the window was ours, so no row said who it was with."""
    page_batch = asset_module("agent", "page_batch")
    build = functools.partial(
        page_batch.items, source="ds", provider="whatsapp", kind="content.message.chat", account="whatsapp"
    )
    ours = {
        "conversation": "972501234567",
        "sender": "Me",
        "mine": True,
        "date": "2026-12-20",
        "time": "18:58",
        "text": "sales engineer",
    }
    theirs = {**ours, "sender": "איש קשר", "mine": False, "title": "איש קשר"}
    named, bare, his = build([{**ours, "title": "איש קשר"}])[0], build([ours])[0], build([theirs])[0]
    assert (named["recipients"], bare["recipients"], his["recipients"]) == (['"איש קשר" <972501234567>'], [], [])
    assert named["external_id"] == bare["external_id"], (
        "who it is to is not part of a message's identity: no second copy"
    )


async def test_a_reaction_under_a_page_message_lands_on_it_and_is_never_a_message(worker, selected, tmp_path):
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.builtin.source_item import SourceItem
    from flow_sdk.ingest.sync import sync_source

    src = DataSource(
        name=f"WhatsApp Web {tmp_path.name}",
        provider="agent",
        account_key="whatsapp",
        account_identities=[NUMBER],
        config={"connector": "whatsapp", "harness": "claude", "browser": BROWSER},
    )
    await src.save()
    yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()  # inside the source's read window
    said = {
        "conversation": "972541234567",
        "title": "Dana",
        "sender": "Dana",
        "mine": False,
        "sender_id": "972541234567",
        "date": yesterday,
        "time": "09:43",
        "text": "deployed",
        "reactions": [{"emoji": "👍", "mine": True}, {"emoji": "❤️", "mine": False}],
    }
    page_batch, transport = asset_module("agent", "page_batch"), asset_module("agent", "transport")

    async def read(observed):
        batch = tmp_path / "batch.json"
        batch.write_text(
            json.dumps(
                page_batch.items(
                    observed, source=str(src.id), provider="whatsapp", kind="content.message.chat", account=NUMBER
                )
            ),
            encoding="utf-8",
        )
        worker.receipt = {"high_water": "", "account": NUMBER, "items": await transport.read_batch(batch, str(src.id))}
        await sync_source(src)
        return await SourceItem.get_all({"data_source_id": str(src.id)})

    await read([said])
    rows = await read([said])  # the next read sees the same page: nothing moves
    assert len(rows) == 1, "a reaction is state on a message, never a row of its own"
    assert sorted((r.emoji, r.ours) for r in rows[0].reactions) == [("❤️", False), ("👍", True)]


# ── files: the connector's sender attaches them, the text as their caption ────────


def _files(tmp_path, name="report.html", size=200):
    from flow_sdk.builtin.source_item import MessageFile  # noqa: PLC0415

    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return (MessageFile.model_validate(str(path)).to_item(),)


async def test_whatsapp_web_hands_its_sender_the_file_and_the_caption(worker, tmp_path):
    files = _files(tmp_path)
    out = await DataDriver.loaded("agent").send(
        _row(connector="whatsapp", browser=BROWSER), thread_key="972541234567", to="", text="the summary", files=files
    )
    run = worker.sends[0]
    assert (run["files"], run["text"]) == ((files[0].data.path,), "the summary")
    assert out.status == SendStatus.SENT


async def test_a_file_alone_is_a_send(worker, tmp_path):
    files = _files(tmp_path)
    await DataDriver.loaded("agent").send(
        _row(connector="whatsapp", browser=BROWSER), thread_key="972541234567", to="", text="", files=files
    )
    assert worker.sends[0]["files"] == (files[0].data.path,)


async def test_a_connector_whose_sender_attaches_nothing_refuses_a_file_before_any_worker(worker, tmp_path):
    with pytest.raises(ValueError, match="does not send files"):
        await DataDriver.loaded("agent").send(
            _row(connector="telegram", browser=BROWSER),
            thread_key="123456789",
            to="",
            text="hi",
            files=_files(tmp_path),
        )
    assert worker.sends == []


async def test_a_file_past_the_connectors_limit_is_refused_before_any_worker(worker, tmp_path, monkeypatch):
    profiles = asset_module("agent").CONNECTOR_PROFILES
    small = profiles["whatsapp"].send_files.model_copy(
        update={"max_bytes": {k: 100 for k in profiles["whatsapp"].send_files.kinds}}
    )
    monkeypatch.setitem(profiles, "whatsapp", dataclasses.replace(profiles["whatsapp"], send_files=small))
    with pytest.raises(ValueError, match="at most"):
        await DataDriver.loaded("agent").send(
            _row(connector="whatsapp", browser=BROWSER),
            thread_key="972541234567",
            to="",
            text="hi",
            files=_files(tmp_path),
        )
    assert worker.sends == []


def test_the_transport_takes_what_any_connector_sender_attaches():
    module = asset_module("agent")
    assert module.AgentSource.files.kinds >= module.CONNECTOR_PROFILES["whatsapp"].send_files.kinds


def test_a_connector_with_no_profile_is_refused_when_the_source_is_configured():
    with pytest.raises(ValueError, match="has no profile"):
        AgentSource.Config(connector="fax")
