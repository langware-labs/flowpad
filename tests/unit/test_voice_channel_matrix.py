"""What is particular to voice, on its three channels: phone (Twilio → SIP) × browser (mic + speakers) ×
sound file, each over its driver's own ``Double`` (``data_driver/<voice_*>/tests/matrix.py``). What any
channel people call must do — one conversation, every sentence once and in order, a stranger refused — is the
shared suite's (``flow_sdk/ingest/channel_suite.py``).

Providers are data here, never branches: what differs per channel the ``Double`` says.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.builtin import agent_calls
from flow_sdk.builtin.agent_calls import CALL_ENDED, CALL_FAILED, call_started
from flow_sdk.builtin.agent_serve import admits
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.conversation_channel import channel_spec
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import SourceStatus
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.external_apis.voice import live
from flow_sdk.external_apis.voice.testing import FILLER, GREETING
from flow_sdk.ingest import channel_suite
from flow_sdk.ingest.channel_suite import AnsweringAgent
from flow_sdk.ingest.driver_registry import SHIPPED_ROOT, load_module
from flow_sdk.sources.errors import SourceError
from flow_sdk.sources.testing import Subject as ConformanceSubject
from flow_sdk.sources.testing import checks_for
from flow_sdk.sources.values.call import IncomingCall
from flow_sdk.sources.voice import VoiceChannel, person_profile
from flow_sdk.stream_inbox.agent_scope import resolve_agent_stream_inbox_scope

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30), pytest.mark.usefixtures("fresh_user_scope")]  # do not increase timeout without approval

VOICE_CHANNELS = ("voice_phone", "voice_browser", "voice_file")


@pytest.fixture
async def line(request, monkeypatch):
    """An agent's line of the channel named, over its double."""
    async with load_module(SHIPPED_ROOT / request.param / "tests", "matrix").Double() as double:
        monkeypatch.setattr(DataDriver.loaded(request.param), "credentials_for", double.credentials)
        async with channel_suite.line(double) as subject:
            yield subject


on = pytest.mark.parametrize


async def test_each_way_of_starting_a_call_has_one_shipped_channel():
    assert sorted(DataDriver.loaded(name).cls.capabilities.calls.value for name in VOICE_CHANNELS) == ["clip", "dial", "webrtc"]


@on("line", VOICE_CHANNELS, indirect=True)
async def test_a_call_on_any_voice_channel_reads_as_the_same_kind_of_thread(line):
    from flow_sdk.builtin.deployment_timeline import threads
    from flow_sdk.tags import on_tag

    partials: list[dict] = []

    async def seen(event):
        partials.append(dict(event.data or {}))

    stop = on_tag("voice.call.partial", seen)
    try:
        conversation = await line.hold(await line.ring())
    finally:
        stop()
    agent, double = line.agent.agent, line.double

    # One channel, `voice`, whatever carried it, in the agent's stream inbox; stored alike on all three.
    assert line.source.channel == "voice"
    assert conversation in set(map(str, (await resolve_agent_stream_inbox_scope(agent.id)).conversation_ids))
    rows = await SourceItem.get_all({"data_source_id": str(line.source.id)})
    assert {r.kind for r in rows} == {"content.message.chat"}
    assert {type(r.data).spec_kind for r in rows if r.data is not None} == {"ingest.message.voice"}

    # Each side is itself: the caller by address, the voice as the agent.
    messages = await FlowMessage.get_all({"conversation_id": conversation})
    heard = next(m for m in messages if m.text == double.fake.utterance)
    assert (heard.origin.kind, heard.sender.kind, heard.sender.address) == ("voice", "external", double.sender)
    answered = next(m for m in messages if m.text == double.fake.spoken[-1])
    assert (answered.sender.kind, answered.sender.id) == ("agent", str(agent.id))

    # On the deployment the whole call is ONE thread, ended once the line is down.
    timeline = (await threads(await agent.local_deployment())).threads
    (thread,) = [t for t in timeline if t.conversation_id == conversation]
    assert (thread.status, thread.channel, thread.messages) == ("ended", "voice", len(messages)), thread

    if line.capabilities.calls.live:  # the voice greets, and the caller's words are announced as they come
        assert [p["text"] for p in partials if p["conversation_id"] == conversation][-1] == double.fake.utterance
        assert double.fake.spoken[:2] == [GREETING, FILLER]
    if double.keeps_audio:
        clips = [a for r in rows for a in getattr(r.data, "attachments", ())]
        assert len(clips) == 2 and all(c.data.path for c in clips), clips


@on("line", ["voice_phone"], indirect=True)
async def test_a_call_the_agent_places_is_one_conversation_with_whom_it_called(line):
    """``line.start`` on a phone dials; the note that placed the call, every sentence of it and its end
    are ONE conversation, addressed to the person called, begun and ended."""
    double, brief = line.double, "Confirm tomorrow's delivery window."
    conversation = await line.source.start(to=double.sender, body=brief)
    assert conversation.address == [double.sender] and conversation.started_at is not None
    assert len(double.dials) == 1, "start on a phone line dials"

    call = await double.ring_back(DataDriver.loaded("voice_phone"), line.source)
    assert await line.hold(call) == str(conversation.id)
    said = await line.said_in(str(conversation.id))
    assert said[0] == ("agent", f"Calling {double.sender}: {brief}") and said[-1] == ("agent", CALL_ENDED), said
    ended = await Conversation.get_one({"id": str(conversation.id)})
    assert ended.address == [double.sender] and ended.ended_at is not None
    assert len(await Conversation.get_all({"channel_source_id": str(line.source.id)})) == 1
    # The voice opens with why it calls: it cannot be told later.
    (session,) = double.fake.sessions
    assert brief in session["instructions"] and session["input"][0]["content"][0]["text"] == live.OPEN_PLACED


async def _by_button(source, to: str) -> None:
    await agent_calls.start(source, {"to": to, "brief": "Say hello."})


async def _by_message(source, to: str) -> None:
    await source.start(to=to, body="Say hello.")


STRANGER = "+14155550123"


@on("place", [_by_button, _by_message])
@on("on_the_line, why", [
    ({}, "not among the people this line may call"),
    ({"open_to_all": True}, "not among the people this line may call"),  # that is who calls in
    ({"config": {"open_dialer": True}, "blocked_senders": [STRANGER]}, "is blocked on this line"),
    ({"status": SourceStatus.DISABLED.value, "allowed_senders": [STRANGER]}, "is disabled"),
])
@on("line", ["voice_phone"], indirect=True)
async def test_a_call_the_line_may_not_place_is_never_dialled(line, place, on_the_line, why):
    for name, value in on_the_line.items():
        setattr(line.source, name, {**line.source.config, **value} if name == "config" else value)
    await line.source.save()
    with pytest.raises((ValueError, RuntimeError, SourceError), match=why):
        await place(line.source, STRANGER)
    assert line.double.dials == [] and not await SourceItem.get_all({"data_source_id": str(line.source.id)})


@on("place", [_by_button, _by_message])
@on("line", ["voice_phone"], indirect=True)
async def test_an_open_dialer_calls_anybody_and_holds_the_call_when_they_answer(line, place):
    line.source.config = {**line.source.config, "open_dialer": True}
    await line.source.save()
    await place(line.source, STRANGER)
    assert [d["To"] for d in line.double.dials] == [STRANGER]
    call = await line.double.ring_back(DataDriver.loaded("voice_phone"), line.source)
    assert (await line.said_in(await line.hold(call)))[-1] == ("agent", CALL_ENDED)
    # Anybody may be called; who may call in is as it was.
    assert not admits(line.source, STRANGER)


@on("line", ["voice_phone"], indirect=True)
async def test_a_call_that_cannot_be_taken_says_so_in_its_conversation(line):
    line.double.fake.refuses = True
    call = await line.ring()
    conversation = await line.hold(call)
    assert await line.said_in(conversation) == [("agent", call_started(call)), ("agent", CALL_FAILED)]
    assert (await Conversation.get_one({"id": conversation})).ended_at is not None


@on("line", ["voice_phone"], indirect=True)
async def test_a_ring_on_a_line_that_is_off_is_refused_for_that_reason(line, caplog):
    line.source.status = SourceStatus.DISABLED.value
    line.double.fake.refuses = True  # the caller has hung up before we refuse them: still nothing is kept
    with caplog.at_level(logging.INFO, logger="flow_sdk.builtin.agent_calls"):
        assert await line.hold(await line.ring()) is None
    assert f"refused: the line is {SourceStatus.DISABLED.value}" in caplog.text
    assert line.double.fake.verbs() == ["reject"] and "failed" not in caplog.text
    assert not await SourceItem.get_all({"data_source_id": str(line.source.id)})


@on("line", VOICE_CHANNELS, indirect=True)
async def test_a_call_with_somebody_on_it_is_hung_up_by_a_person_or_the_agent(line):
    """The channel says it can (a sound file has nobody to hang up on); then the app has the button, the agent the
    command, and the voice, which cannot hang up, hands the goodbye over."""
    live_call, spec = line.capabilities.calls.live, channel_spec("voice", line.source.provider)
    assert [a.id for a in spec.actions if a.ends] == (["hang_up"] if live_call else []) and spec.app == ""
    conversation = await line.hold(await line.ring())
    (turn,) = line.agent.turns
    assert (f"flow conversation close {conversation}" in turn.body) is live_call
    assert turn.tools == ((agent_calls.MAY_CLOSE,) if live_call else ())
    assert "says goodbye or asks to hang up, always delegate" in agent_calls.voice_instructions(line.agent.agent, "Ada")


@on("line", ["voice_phone", "voice_browser"], indirect=True)
async def test_what_is_written_into_a_live_call_is_said_on_it_once(line, monkeypatch):
    """A message sent to somebody who is on the line is spoken there, word for word, and kept once."""
    text = "The van is outside."

    async def run(turn):  # while the agent works on the caller's question, somebody writes into the call
        (call,) = await Conversation.get_all({"channel_source_id": str(line.source.id)})
        await call.send(text)
        return await AnsweringAgent.run(line.agent, turn)

    monkeypatch.setattr(line.agent, "run", run)
    await line.hold(await line.ring())
    rows = await SourceItem.get_all({"data_source_id": str(line.source.id)})
    assert [r.body for r in rows].count(text) == 1 and len({r.thread_key for r in rows}) == 1, [r.body for r in rows]
    assert text in [f["content"].split("<say>")[1].split("</say>")[0] for f in line.double.fake.frames if "content" in f]


# ── the kit every source passes ─────────────────────────────────────────────


@on("line", VOICE_CHANNELS, indirect=True)
@on("check", checks_for(VoiceChannel), ids=str)
async def test_a_voice_channel_passes_the_conformance_kit(line, check, monkeypatch):
    """With the person on the line (a sound file has none): what is sent is what they hear, in their call."""
    monkeypatch.setattr(VoiceChannel, "_live", {})
    source = await DataDriver.loaded(line.source.provider).open(line.source)
    person, on_a_call = line.double.sender, line.capabilities.calls.live
    call = IncomingCall(call_id="live_1", caller=person)

    async def picks_up(opened):
        opened.hold(call, live.LiveCall(None, call.call_id))

    await check.run(ConformanceSubject(
        source=lambda: type(source)(source.binding),
        seed=picks_up if on_a_call else None,
        conversation=source.thread(person, call.conversation_key if on_a_call else ""),
        recipient=person_profile("voice", source.account, person),
    ))


# ── sentences out of the provider's fragments ───────────────────────────────


def _call() -> live.LiveCall:
    return live.LiveCall(None, "live_1")


def _events(call: live.LiveCall) -> list[tuple[str, str]]:
    seen = []
    while not call._arrived.empty():
        event = call._arrived.get_nowait()
        if event.kind != "partial":
            seen.append((event.kind, event.text))
    return seen


async def test_each_side_is_its_own_sentence_until_it_pauses():
    call = _call()
    call._hear("heard", "I need", 0, 400)
    call._hear("said", "Got it.", 300, 600)  # a backchannel does not cut the caller's sentence
    call._hear("said", "\n\n", 600, 800)
    call._hear("heard", " a taxi.", 1200, 1600)
    call._hear("heard", "Tomorrow.", 2600, 3000)  # a second later
    for side in ("heard", "said"):
        call._finish(side)
    assert _events(call) == [("heard", "I need a taxi."), ("heard", "Tomorrow."), ("said", "Got it.")]


async def test_the_agents_answer_is_a_sentence_of_its_own_right_after_a_filler():
    call = _call()
    call._hear("said", "Let me", 0, 200)
    call._told = 1  # the answer was handed over while the filler is still being said
    call._hear("said", " check that.", 200, 600)
    call._hear("said", "42 taxis.", 600, 1000)
    call._hear("said", "All free.", 1000, 1400)
    call._finish("said")
    assert _events(call) == [("said", "Let me check that."), ("said", "42 taxis. All free.")]


async def test_what_we_had_it_say_is_no_news_and_ends_where_the_next_text_begins():
    """The conversation holds it already. It comes back near our words, not equal, and its period may come glued to
    the answer behind it."""
    call = _call()
    await call.say("The van is outside at 10:00.")
    call._told = 2  # and the answer
    call._hear("said", "The van is outside at ten", 0, 900)
    call._hear("said", ". You", 900, 1100)
    call._hear("said", " have two meetings.", 1100, 1700)
    call._finish("said")
    assert _events(call) == [("said", "You have two meetings.")]


async def test_a_sentences_time_counts_from_the_first_words_not_from_when_the_line_opened():
    call, now = _call(), datetime.now(timezone.utc)
    call._opened = now - timedelta(seconds=7)  # a browser that took its time to connect
    call._hear("said", "Hello.", 0, 200)
    call._finish("said")
    assert call._arrived.get_nowait().began_at >= now - timedelta(milliseconds=200)


async def test_a_side_that_falls_silent_has_finished_its_sentence(monkeypatch):
    """Nothing more comes on the line: the pause alone ends the sentence."""
    from types import SimpleNamespace

    monkeypatch.setattr(live, "PAUSE_SECONDS", 0.02)
    silence = asyncio.Event()

    class Line:
        words = [SimpleNamespace(type="session.input_transcript.delta", delta="Hello?", start_ms=0, end_ms=0)]

        async def recv(self):
            return self.words.pop() if self.words else await silence.wait()

    call = _call()
    reader = asyncio.get_running_loop().create_task(call._read(Line()))
    assert [(await call._arrived.get()).kind for _ in range(2)] == ["partial", "heard"]
    reader.cancel()
