"""`flow channels`: a channel name resolves to one source, never a guess; `items` filters by text and a floor;
the `channels` skill names only commands that exist."""
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.cli.commands import channels_cmd

SKILL = Path(__file__).resolve().parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/channels/SKILL.md"


async def _source(channel, name, health="ok"):
    source = DataSource(name=name, provider="rss", config={"feed_url": "https://example.test/feed"}, channel=channel, health=health)
    await source.save()
    return source


async def _pick(monkeypatch, **body):
    async def fake_body():
        return body

    monkeypatch.setattr(DataSource, "_body", staticmethod(fake_body))
    answer = (await DataSource.pick_action(DataSource)).model_dump()
    return answer["data"].get("source", {}).get("name") if answer["status"] == "SUCCESS" else answer["data"]["error_code"]


async def test_pick_never_guesses(monkeypatch):
    ch = f"ch-{mint_uuid()}"
    personal = await _source(ch, "personal")
    await _source(ch, "company", health="config_error")
    assert await _pick(monkeypatch, channel=ch) == "personal", "a find uses the only working account"
    assert await _pick(monkeypatch, channel=ch, sending=True) == "AMBIGUOUS_SOURCE", "a send never picks the account"
    assert await _pick(monkeypatch, channel=ch, sending=True, source_id=str(personal.id)) == "personal"
    assert await _pick(monkeypatch, channel=f"none-{mint_uuid()}") == "NO_CHANNEL"
    broken = f"ch-{mint_uuid()}"
    await _source(broken, "down", health="config_error")
    assert await _pick(monkeypatch, channel=broken) == "CHANNEL_BROKEN"


async def test_items_match_text_and_sender_after_the_floor():
    source = await _source("", f"find-{mint_uuid()}")
    for ext, who, body, at in [("1", "Dana Levi", "see you", "2026-11-20T10:00:00+00:00"),
                               ("2", "Yossi", "the contract from dana", "2026-11-21T10:00:00+00:00"),
                               ("3", "Dana Levi", "old", "2026-01-01T10:00:00+00:00"),
                               ("4", "Avi", "unrelated", "2026-11-22T10:00:00+00:00")]:
        await SourceItem(data_source_id=source.id, provider="rss", kind="content.feed.item", external_id=ext,
                         author_display=who, body=body, occurred_at=at).save()
    floor = datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert [r["external_id"] for r in await source.recent_items(text="dana", since=floor)] == ["2", "1"]
    assert len(await source.recent_items(since=floor)) == 3, "no text: everything after the floor"


def test_send_refusal_sends_nothing(monkeypatch):
    from typer.testing import CliRunner

    calls = []
    monkeypatch.setattr(channels_cmd, "_url", lambda path: path)
    monkeypatch.setattr(channels_cmd, "post_graph_json", lambda url, body, on_error: on_error(409, {"message": "x", "data": {"error_code": "AMBIGUOUS_SOURCE"}}))
    monkeypatch.setattr(channels_cmd, "_source_action", lambda *a, **k: calls.append(a))
    result = CliRunner().invoke(channels_cmd.channels_app, ["send", "linkedin", "--to", "x", "--text", "hi"])
    assert result.exit_code == channels_cmd.EXIT_REFUSED and "AMBIGUOUS_SOURCE" in result.output and calls == []


def _pick_and_thread(monkeypatch, *, conversation):
    """Stub `channels_cmd` so `pick` resolves to `src1` and `conversation-for-thread` returns
    `conversation` (a cid, or None for a thread with no conversation here)."""
    from typer.testing import CliRunner  # noqa: PLC0415

    monkeypatch.setattr(channels_cmd, "_url", lambda path: path)

    def graph(url, body, on_error):
        if url == "data_source/pick":
            return {"source": {"source_id": "src1"}}
        if url == "conversation-for-thread":
            assert body == {"data_source_id": "src1", "thread_key": "T", "channel": "whatsapp"}
            return {"conversation_id": conversation} if conversation else None
        raise AssertionError(f"unexpected graph call {url}")

    monkeypatch.setattr(channels_cmd, "post_graph_json", graph)
    return CliRunner()


def test_send_to_cold_recipient_uses_source_send(monkeypatch):
    """A `--to` with no prior conversation stays on the source `send` — the one path that addresses
    a recipient never heard from."""
    monkeypatch.setattr(channels_cmd, "_url", lambda path: path)
    monkeypatch.setattr(channels_cmd, "post_graph_json", lambda url, body, on_error: {"source": {"source_id": "src1"}})
    sent = []
    monkeypatch.setattr(channels_cmd, "_source_action", lambda sid, action, payload=None, **k: sent.append((sid, action, payload)) or {"sent": True})
    from typer.testing import CliRunner  # noqa: PLC0415

    result = CliRunner().invoke(channels_cmd.channels_app, ["send", "linkedin", "--to", "x", "--text", "hi"])
    assert result.exit_code == 0, result.output
    assert sent and sent[0][1] == "send" and sent[0][2]["to"] == "x"


def test_send_thread_with_conversation_reflects_onto_reply(monkeypatch):
    """A `--thread` whose conversation exists here goes out through the conversation reply path
    (files, quoting, capability check), never the poorer source `send`."""
    from flow_sdk.cli.commands import conversation_cmd  # noqa: PLC0415

    runner = _pick_and_thread(monkeypatch, conversation="C")
    sent, replied = [], []
    monkeypatch.setattr(channels_cmd, "_source_action", lambda *a, **k: sent.append(a) or {})
    monkeypatch.setattr(conversation_cmd, "post_channel_reply", lambda cid, text, files, **k: replied.append((cid, text, files, k)) or {"sent": True})
    result = runner.invoke(channels_cmd.channels_app, ["send", "whatsapp", "--thread", "T", "--text", "hi"])
    assert result.exit_code == 0, result.output
    assert replied == [("C", "hi", [], {"wait": True})] and sent == [], "the command waits for the channel's answer"


def test_send_thread_with_a_file_hands_the_file_to_the_reply(monkeypatch, tmp_path):
    """`--file` on a thread rides the conversation reply, waited, with the text as its caption."""
    from flow_sdk.cli.commands import conversation_cmd  # noqa: PLC0415

    f = tmp_path / "report.html"
    f.write_text("<p>x</p>")
    runner = _pick_and_thread(monkeypatch, conversation="C")
    replied = []
    monkeypatch.setattr(conversation_cmd, "post_channel_reply", lambda cid, text, files, **k: replied.append((cid, text, files, k)) or {"sent": True})
    result = runner.invoke(channels_cmd.channels_app, ["send", "whatsapp", "--thread", "T", "--text", "hi", "--file", str(f)])
    assert result.exit_code == 0, result.output
    assert replied == [("C", "hi", [str(f)], {"wait": True})]


def test_a_waited_reply_answers_what_the_channel_did(monkeypatch):
    """`channels send --thread` asks the reply path to wait: a send the channel did not take is a
    refusal carrying the channel's own word, never `accepted`; one it took says `sent`."""
    import asyncio  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415

    from flow_sdk.builtin.agentic_process.launch_health import LaunchError  # noqa: PLC0415
    from flow_sdk.ingest.driver_runtime import SendOutcome  # noqa: PLC0415
    from flow_sdk.stream_inbox import outbound  # noqa: PLC0415

    answers = [LaunchError.of("unknown", "body_mismatch"), SendOutcome(external_id="m1")]

    class Driver:
        async def send(self, source, **_):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    target = SimpleNamespace(driver=Driver(), source=SimpleNamespace(id="s1", provider="agent"), channel="whatsapp", to="972500000000", thread_key="972500000000", subject="", in_reply_to="")

    async def resolve(conversation_id, *, source_id=None):
        return target

    monkeypatch.setattr(outbound, "resolve_reply_target", resolve)
    monkeypatch.setattr(outbound, "outgoing_files", lambda target, files: ())
    failed = asyncio.run(outbound.dispatch_channel_reply("c1", text="hi", wait=True))
    assert failed.status_code == 422 and "body_mismatch" in failed.message
    sent = asyncio.run(outbound.dispatch_channel_reply("c1", text="hi", wait=True))
    assert sent.data == {"accepted": True, "channel": "whatsapp", "to": "972500000000", "status": "sent"}


def test_send_file_without_conversation_is_refused(monkeypatch, tmp_path):
    """A file needs a conversation to ride; a thread with none here is refused before anything is sent."""
    from flow_sdk.cli.commands import conversation_cmd  # noqa: PLC0415

    f = tmp_path / "a.txt"
    f.write_text("x")
    runner = _pick_and_thread(monkeypatch, conversation=None)
    sent, replied = [], []
    monkeypatch.setattr(channels_cmd, "_source_action", lambda *a, **k: sent.append(a) or {})
    monkeypatch.setattr(conversation_cmd, "post_channel_reply", lambda *a, **k: replied.append(a) or {})
    result = runner.invoke(channels_cmd.channels_app, ["send", "whatsapp", "--thread", "T", "--file", str(f)])
    assert result.exit_code == channels_cmd.EXIT_REFUSED, result.output
    assert sent == [] and replied == []


def test_skill_names_only_commands_that_exist():
    from flow_sdk.cli.commands.contacts_cmd import contacts_app

    for name, app in (("channels", channels_cmd.channels_app), ("contacts", contacts_app)):
        named = set(re.findall(rf"flow {name} (\w+)", SKILL.read_text()))
        assert named and named <= {c.name for c in app.registered_commands}, name




def _check_rig(monkeypatch, *, health="ok", identities=("972500000000",), sent_ok=True, found=True):
    """`channels check` against a stubbed backend; records the calls it made."""
    from typer.testing import CliRunner  # noqa: PLC0415

    from flow_sdk.cli.commands import conversation_cmd  # noqa: PLC0415

    calls: list = []
    monkeypatch.setattr(channels_cmd, "_url", lambda path: path)
    monkeypatch.setattr(channels_cmd, "_get", lambda path: [{"id": "src1", "channel": "whatsapp", "account_identities": list(identities)}])

    def graph(url, body, on_error):
        if url == "data_source/pick":
            return {"source": {"source_id": "src1"}}
        if url == "conversation-for-thread":
            return {"conversation_id": "C"}
        raise AssertionError(url)

    def action(source_id, name, payload=None, **_):
        calls.append(name)
        if name == "sync":
            return {"health": health, "error_detail": "" if health == "ok" else "signed out", "created": 1, "updated": 0}
        if name == "items":
            return {"items": [{"id": "m1"}] if found else []}
        raise AssertionError(name)

    def reply(cid, text, files, **k):
        calls.append(("reply", cid, text.splitlines()[1], k))
        if not sent_ok:
            raise SystemExit(7)
        return {"status": "sent"}

    monkeypatch.setattr(channels_cmd, "post_graph_json", graph)
    monkeypatch.setattr(channels_cmd, "_source_action", action)
    monkeypatch.setattr(conversation_cmd, "post_channel_reply", reply)
    return CliRunner(), calls


def test_check_reads_sends_to_itself_and_reads_back(monkeypatch):
    runner, calls = _check_rig(monkeypatch)
    result = runner.invoke(channels_cmd.channels_app, ["check", "whatsapp"])
    assert result.exit_code == 0, result.output
    assert calls[0] == "sync" and calls[1] == ("reply", "C", "- read ok", {"wait": True}) and calls[2] == "items"


def test_check_stops_at_the_first_failed_step(monkeypatch):
    runner, calls = _check_rig(monkeypatch, health="config_error")
    result = runner.invoke(channels_cmd.channels_app, ["check", "whatsapp"])
    assert result.exit_code == channels_cmd.EXIT_REFUSED and "read: signed out" in result.output
    assert calls == ["sync"], "a broken read sends nothing"
    runner, calls = _check_rig(monkeypatch, sent_ok=False)
    result = runner.invoke(channels_cmd.channels_app, ["check", "whatsapp"])
    assert result.exit_code == channels_cmd.EXIT_REFUSED and "items" not in calls


def test_check_without_its_own_number_sends_nothing(monkeypatch):
    runner, calls = _check_rig(monkeypatch, identities=())
    result = runner.invoke(channels_cmd.channels_app, ["check", "whatsapp"])
    assert result.exit_code == 0 and calls == ["sync"]


async def test_a_channel_parked_as_signed_out_is_picked_so_its_page_is_looked_at_again(monkeypatch):
    """Signing in happens on the page, and nothing tells Flowpad: only a new read sees it. A find reads first,
    so it must reach a channel parked as signed out instead of repeating the old verdict for good."""
    ch = f"wa-{mint_uuid()}"
    parked = DataSource(name="signed out", provider="rss", config={"feed_url": "https://example.test/feed"}, channel=ch,
                        health="config_error", error_code="browser_signed_out")
    await parked.save()
    assert await _pick(monkeypatch, channel=ch) == "signed out", "a find looks at the page again"
    assert await _pick(monkeypatch, channel=ch, sending=True) == "signed out", "a send does too: the sender names the page's state"
    other = f"down-{mint_uuid()}"
    broken = DataSource(name="no key", provider="rss", config={"feed_url": "https://example.test/feed"}, channel=other,
                        health="config_error", error_code="access_denied")
    await broken.save()
    assert await _pick(monkeypatch, channel=other) == "CHANNEL_BROKEN", "a park Flowpad itself hears the end of stays refused"
