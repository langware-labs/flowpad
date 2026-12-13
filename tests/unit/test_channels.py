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


def test_skill_names_only_commands_that_exist():
    from flow_sdk.cli.commands.contacts_cmd import contacts_app

    for name, app in (("channels", channels_cmd.channels_app), ("contacts", contacts_app)):
        named = set(re.findall(rf"flow {name} (\w+)", SKILL.read_text()))
        assert named and named <= {c.name for c in app.registered_commands}, name


