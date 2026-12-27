"""`flow conversation solved` is a help-desk ticket's: on any other conversation it refuses before asking the hub
(it would settle the chat and leave its task open, 2026-12-21). `close` is every conversation's: the app decides
what it means there (``Conversation.close``), and the command answers what it says."""

import json

import pytest
from typer.testing import CliRunner

from flow_sdk.cli.commands import conversation_cmd as cc

CONV = "11111111-aaaa-4bbb-9ccc-000000000010"


class _Resp:
    status_code = 200

    def json(self):
        return {"status": "SUCCESS", "data": {"id": CONV, "status": "closed"}}


@pytest.fixture
def posts(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(cc, "_discover_port", lambda: 1)
    monkeypatch.setattr(cc, "_signed_in", lambda: True)
    monkeypatch.setattr(cc, "_local_post", lambda url, **kw: sent.append((url, kw.get("json"))) or _Resp())
    return sent


def test_a_chat_is_not_solved_as_a_ticket(posts, monkeypatch):
    monkeypatch.setattr(cc, "_conversation_row", lambda port, cid, **kw: {"id": cid, "kind": "direct"})
    result = CliRunner().invoke(cc.conversation_app, ["solved", CONV])
    assert result.exit_code == cc.EXIT_ACTION_FAILED
    assert "NOT_A_TICKET" in result.output and "flow task status done" in result.output
    assert posts == []


@pytest.mark.parametrize("words", [[], ["Thanks, goodbye!"]])
def test_close_hands_the_last_words_to_the_app_and_answers_what_the_conversation_is_now(posts, words):
    result = CliRunner().invoke(cc.conversation_app, ["close", CONV, *words])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output.strip().splitlines()[-1])["status"] == "closed"
    ((url, body),) = posts
    assert url.endswith(f"conversation/{CONV}/close") and body == {"text": "".join(words)}
