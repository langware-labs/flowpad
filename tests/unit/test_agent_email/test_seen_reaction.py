"""While the agent works on a channel message the person sees it was seen; once the answer is out, that it was received.

``answer_one`` asks the message to show it is seen (``react_seen``) before the turn runs, and received
(``react_received``) after the reply. Which emoji, and whether the channel reacts at all, is the message's and its
driver's (test_message_files_and_reactions): a channel without reactions shows nothing.
"""

import asyncio
import json
from types import SimpleNamespace
from typing import NamedTuple

import pytest

import flow_sdk.builtin.agent_serve as agent_serve
from flow_sdk.builtin.agent_serve import TurnEngine, answer_one

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(10)]  # do not increase timeout without approval

SOURCE = SimpleNamespace(id="ds-1", channel="telegram", provider="telegram")


class _Driver:
    pass


class Call(NamedTuple):
    """One thing Flowpad did to the message, with what it said when it replied."""

    name: str
    text: str = ""


class _Message:
    """A channel message that records, in order, what Flowpad does to it."""

    def __init__(self, body: str = "Hello, whats our status"):
        self.data_source_id, self.external_id = "ds-1", "<m-1>"
        self.author_external_id, self.author_display, self.body = "tg-42", "Dana", body
        self.calls: list[Call] = []

    async def react_seen(self):
        self.calls.append(Call(name="react_seen"))
        return "👀"

    async def react_received(self):
        self.calls.append(Call(name="react_received"))
        return "👍"

    async def reply_spec(self, *, body, files=()):
        return body

    async def reply(self, spec):
        self.calls.append(Call(name="reply", text=spec))

    async def ack(self):
        pass


async def _async(value):
    return value


@pytest.fixture
def engine(monkeypatch):
    engine = TurnEngine(SimpleNamespace(name="qa-manager", id="1"), None)

    async def run(turn, process=None):
        return SimpleNamespace(ok=True, text=f"re: {await turn.body()}", detail="", timed_out=False)

    monkeypatch.setattr(engine, "run", run)
    monkeypatch.setattr(agent_serve, "is_own_outgoing", lambda *_: False)
    monkeypatch.setattr(agent_serve, "admits", lambda *_: True)
    monkeypatch.setattr(agent_serve, "conversation_of", lambda *_: _async("conv-1"))
    monkeypatch.setattr(agent_serve, "driver_class", lambda _source: _Driver)
    return engine


async def test_the_message_shows_seen_then_the_reply_then_received(engine):
    message = _Message()

    assert await answer_one(engine, message, source=SOURCE) is True

    assert message.calls == [
        Call(name="react_seen"),
        Call(name="reply", text="re: Hello, whats our status"),
        Call(name="react_received"),
    ]


async def test_a_channel_that_shows_work_hears_the_newest_operation_and_the_end(engine, monkeypatch):
    """Said beside the turn: a slow channel holds nothing back and gets the newest, never a queue of old news."""
    shown, slow = [], asyncio.Event()

    class _Channel:
        async def show_work(self, source, origin, doing, detail):
            shown.append((origin, doing, detail))
            await slow.wait()

    async def run(turn, process=None, on_work=None):
        await asyncio.sleep(0)  # the first notice is on its way
        for name in ("a.csv", "b.csv", "orders.csv"):
            on_work("file_read", name)
        slow.set()
        return SimpleNamespace(ok=True, text="412", detail="", timed_out=False)

    monkeypatch.setattr(engine, "run", run)
    monkeypatch.setattr(agent_serve, "driver_class", lambda _source: SimpleNamespace(shows_work=True))
    monkeypatch.setattr(agent_serve, "loaded_driver", lambda _source: _Channel())
    message = _Message()
    message.origin = "m-1"

    assert await answer_one(engine, message, source=SOURCE) is True
    await asyncio.gather(*agent_serve._NOTICES)
    assert shown[0] == ("m-1", "", "") and shown[-1] == ("m-1", None, "")
    assert ("m-1", "file_read", "a.csv") not in shown


async def test_an_operation_says_a_files_name_and_never_a_path_or_a_command(tmp_path, monkeypatch):
    path = tmp_path / "session.jsonl"

    def wrote(name: str, tool_input: dict) -> None:
        block = {"type": "tool_use", "id": f"t-{name}", "name": name, "input": tool_input}
        line = {
            "type": "assistant",
            "uuid": f"u-{name}",
            "message": {"id": f"m-{name}", "role": "assistant", "content": [block]},
        }
        with path.open("a") as f:
            f.write(json.dumps(line) + "\n")

    said = []
    process = SimpleNamespace(id="p-1", session_id="", driver=SimpleNamespace(name="claude"))
    monkeypatch.setattr(agent_serve, "_transcript_file", lambda _ap: (path if path.exists() else None, None))
    wrote("Read", {"file_path": "/agent/an-earlier-turn.md"})
    on_line = agent_serve._tell_operations(process, lambda *what: said.append(what))
    await on_line("")
    assert said == [], "an earlier turn's work is not this one's"
    wrote("Read", {"file_path": "/agent/data/orders.csv"})
    await on_line("")
    wrote("Bash", {"command": "psql -c 'select secret'"})
    await on_line("")
    assert said == [("file_read", "orders.csv"), ("shell_command", "")]
