"""The behavior and stress cases every message channel passes, chosen by its ``capabilities`` value.

Each case drives a real ``DataSource`` of the channel through the application's own ingestion (a poll pass, or
the push chokepoint) against the channel's ``ChannelDouble``, and reads what landed as ``SourceItem`` rows. A
channel people call is rung instead of written to: its cases hold whole calls against its ``CallDouble`` and read
the conversation each left. A channel's author runs the same cases: ``cases_for(cls)``, then
``await case.run(Subject(...))``; a line people call comes as a ``Subject`` from ``line(double)``.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable

from flow_sdk.sources.capabilities import Arrival, Calls, ChannelCapabilitiesSpec, Threads
from flow_sdk.sources.testing.double import CallDouble, ChannelDouble, Failing, Taking

#: Messages in a burst: more than one page on every channel (the largest shipped page is 100). Sized to what the
#: application really does per message once the StreamInbox projection is on (about 0.2 s to place one in its conversation),
#: so the case holds its cap whether or not an earlier test turned that projection on.
BURST = 120


class AnsweringAgent:
    """The agent a line belongs to, in a call case: it answers every turn at once, each with words of its own,
    and no worker runs. What it was asked is kept in ``turns``. ``last_words``: it ends the call instead, with these."""

    def __init__(self, agent: Any):
        self.agent = agent
        self.turns: list = []
        self.last_words = ""

    def answer_to(self, turn: Any) -> str:
        return f"Answer {self.turns.index(turn) + 1} to you."

    async def run(self, turn: Any) -> Any:
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        self.turns.append(turn)
        if self.last_words:
            conversation = await Conversation.get_by_id(turn.session.removeprefix("conversation-"))
            await conversation.close(self.last_words)
        return PromptResult.satisfied("answered", text=self.answer_to(turn))


@dataclass
class Subject:
    """One saved, active source of the channel and the double it reads. ``agent``: who owns a line people call."""

    source: Any
    double: ChannelDouble | CallDouble
    capabilities: ChannelCapabilitiesSpec
    agent: AnsweringAgent | None = None

    async def ring(self) -> Any:
        """Somebody calls the line: the call the runtime is handed."""
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

        return await self.double.ring(DataDriver.loaded(self.double.provider), self.source)

    async def hold(self, call: Any) -> str | None:
        """Hold one call to its end: the conversation it left."""
        from flow_sdk.builtin.agent_calls import answer_call  # noqa: PLC0415

        return await answer_call(self.agent, self.source, call)

    async def said_in(self, conversation_id: str) -> list[tuple[str, str]]:
        """A conversation as ``(who, text)``, oldest first: ``external`` is the caller, ``agent`` us."""
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

        conversation = await Conversation.get_one({"id": conversation_id})
        return [(m.sender.kind, m.text) for m in await conversation.messages()]

    async def take(self, delivered: dict) -> None:
        """Ingest one delivery the way the backend does: the channel's own door, the push chokepoint, or a poll pass."""
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
        from flow_sdk.ingest.sync import sync_source  # noqa: PLC0415

        if isinstance(self.double, Taking):
            await self.double.take(self.source, delivered)
        elif delivered.get("path"):
            raw = delivered["body"]
            await DataDriver.loaded(self.double.provider).ingest_pushed(
                self.source, json.loads(raw), headers=delivered["headers"], raw=raw
            )
        else:
            await sync_source(self.source)

    async def drain(self, expect: int, marker: str) -> list:
        """Poll until ``expect`` rows carry ``marker`` or a pass adds nothing; the rows that carry it."""
        from flow_sdk.ingest.sync import sync_source  # noqa: PLC0415

        seen = -1
        for _ in range(expect + 5):
            rows = await self.rows(marker)
            if len(rows) >= expect or len(rows) == seen:
                return rows
            seen = len(rows)
            await sync_source(self.source)
        return await self.rows(marker)

    async def rows(self, marker: str) -> list:
        """The inbound rows whose text carries ``marker``."""
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

        rows = await SourceItem.get_all({"data_source_id": str(self.source.id)})
        return [r for r in rows if marker in (r.body or "") and not r.sent_by_us]


@asynccontextmanager
async def line(double: CallDouble) -> AsyncIterator[Subject]:
    """A line people call, over its open double: saved, active, owned by an ``AnsweringAgent``. Gone at the end."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415
    from flow_sdk.ingest.testing import make_data_source  # noqa: PLC0415

    name = f"suite {double.provider} {uuid.uuid4().hex[:6]}"
    agent = Agent(name=name, worker_type="claude", system_prompt="Be brief.")
    await agent.save()
    source = make_data_source(
        double.provider, name=name, config=dict(double.config), owner=agent.typeid, status=SourceStatus.ACTIVE.value,
        allowed_senders=[double.sender], **dict(double.fields),
    )
    await source.save()
    try:
        capabilities = DataDriver.loaded(double.provider).cls.capabilities
        yield Subject(source, double, capabilities, AnsweringAgent(agent))
    finally:
        await source.delete()
        await agent.delete()


@dataclass(frozen=True)
class Case:
    name: str
    applies: Callable[[ChannelCapabilitiesSpec], bool]
    run: Callable[[Subject], Awaitable[None]]
    #: A stress case: wall-clock-bound, run in the long tier.
    stress: bool = False


CASES: list[Case] = []


def case(applies: Callable[[ChannelCapabilitiesSpec], bool], *, stress: bool = False):
    def register(fn: Callable[[Subject], Awaitable[None]]) -> Callable[[Subject], Awaitable[None]]:
        CASES.append(Case(fn.__name__, applies, fn, stress))
        return fn

    return register


def cases_for(capabilities: ChannelCapabilitiesSpec, *, stress: bool = False) -> list[Case]:
    return [c for c in CASES if c.stress == stress and c.applies(capabilities)]


def _arrives(caps: ChannelCapabilitiesSpec) -> bool:
    """Written messages reach us (a line people call is rung, not written to)."""
    return caps.calls is Calls.NONE and bool(caps.arrival & {Arrival.POLL, Arrival.PUSH})


def _polls(caps: ChannelCapabilitiesSpec) -> bool:
    return caps.calls is Calls.NONE and Arrival.POLL in caps.arrival


def _called(caps: ChannelCapabilitiesSpec) -> bool:
    return caps.calls is not Calls.NONE


def _live(caps: ChannelCapabilitiesSpec) -> bool:
    return caps.calls.live


def _marker() -> str:
    return f"m{uuid.uuid4().hex[:10]}"


def _once(rows: list, texts: list[str], what: str) -> None:
    bodies = [r.body or "" for r in rows]
    counts = {t: sum(1 for b in bodies if t in b.split()) for t in texts}
    missing = [t for t, n in counts.items() if n == 0]
    doubled = [t for t, n in counts.items() if n > 1]
    assert not missing and not doubled, f"{what}: {len(missing)} skipped ({missing[:3]}), {len(doubled)} doubled ({doubled[:3]})"


@case(_arrives)
async def a_message_that_arrives_is_ingested_once(s: Subject) -> None:
    marker = _marker()
    delivered = s.double.deliver(f"hello {marker}", sender=s.double.sender)
    await s.take(delivered)
    await s.take(delivered) if delivered.get("path") else await s.drain(1, marker)
    assert len(await s.rows(marker)) == 1, "one delivery is one record, however often it is read or pushed"


@case(lambda c: _arrives(c) and c.threads is Threads.NATIVE)
async def a_late_reply_on_an_old_thread_joins_its_root_once(s: Subject) -> None:
    marker = _marker()
    root = s.double.deliver(f"root {marker}", sender=s.double.sender)
    await s.take(root)
    for n in range(12):
        await s.take(s.double.deliver(f"between{n} {marker}", sender=s.double.sender))
    late = s.double.deliver(f"late {marker}", sender=s.double.sender, thread=root["thread"])
    await s.take(late)
    rows = await s.drain(14, marker)
    replies = [r for r in rows if "late" in (r.body or "").split()]
    roots = [r for r in rows if "root" in (r.body or "").split()]
    assert len(replies) == 1 and len(roots) == 1, f"late reply rows: {len(replies)}, root rows: {len(roots)}"
    assert replies[0].thread_key == roots[0].thread_key, "the reply is in its root's thread"


@case(_polls)
async def a_failed_read_loses_nothing_and_does_not_park_the_source(s: Subject) -> None:
    from flow_sdk.builtin.data_source import DataSource, SourceStatus  # noqa: PLC0415
    from flow_sdk.ingest.sync import sync_source  # noqa: PLC0415

    assert isinstance(s.double, Failing), f"{s.double.provider}: a channel that reads has a double that can fail a read"
    marker = _marker()
    texts = [f"f{n}{marker}" for n in range(3)]
    for text in texts:
        s.double.deliver(f"{text} {marker}", sender=s.double.sender)
    for status in (503, 429):
        s.double.fail_next(status)
        await sync_source(s.source)
    _once(await s.drain(3, marker), texts, "after a failed read")
    row = await DataSource.get_by_id(str(s.source.id))
    assert row.status == SourceStatus.ACTIVE.value, f"a provider failure parked the source: {row.status} ({row.setup_detail})"


@case(_arrives, stress=True)
async def a_burst_across_passes_is_ingested_once_each(s: Subject) -> None:
    marker = _marker()
    texts = [f"b{n}x{marker}" for n in range(BURST)]
    pushed = []
    for text in texts:
        delivered = s.double.deliver(f"{text} {marker}", sender=s.double.sender)
        if delivered.get("path"):
            pushed.append(delivered)
    for delivered in pushed + pushed[: BURST // 10]:  # a provider re-delivers some
        await s.take(delivered)
    _once(await s.drain(BURST, marker), texts, f"a burst of {BURST}")


@case(lambda c: _arrives(c) and c.threads is Threads.NATIVE, stress=True)
async def late_replies_on_many_old_threads_each_join_their_root(s: Subject) -> None:
    marker = _marker()
    roots = [s.double.deliver(f"r{n}x{marker} {marker}", sender=s.double.sender) for n in range(50)]
    for delivered in roots:
        if delivered.get("path"):
            await s.take(delivered)
    await s.drain(50, marker)
    for n, root in enumerate(roots):
        delivered = s.double.deliver(f"y{n}x{marker} {marker}", sender=s.double.sender, thread=root["thread"])
        if delivered.get("path"):
            await s.take(delivered)
    rows = await s.drain(100, marker)
    _once(rows, [f"r{n}x{marker}" for n in range(50)] + [f"y{n}x{marker}" for n in range(50)], "50 threads")
    thread_of = {(r.body or "").split()[0]: r.thread_key for r in rows}
    apart = [n for n in range(50) if thread_of.get(f"y{n}x{marker}") != thread_of.get(f"r{n}x{marker}")]
    assert not apart, f"{len(apart)} late replies left their root's thread ({apart[:5]})"


@case(_called)
async def a_call_is_one_conversation_with_every_sentence_once_in_order_from_its_side(s: Subject) -> None:
    from flow_sdk.builtin.agent_calls import CALL_ENDED, call_started  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    call = await s.ring()
    conversation = await Conversation.get_one({"id": await s.hold(call)})
    assert str(conversation.owner) == str(s.agent.agent.typeid) and conversation.ended_at is not None
    said = await s.said_in(str(conversation.id))
    ours = [text for who, text in said if who == "agent"]
    assert ours == [call_started(call), *s.double.fake.spoken, CALL_ENDED], said
    assert [text for who, text in said if who != "agent"] == [s.double.fake.utterance], said
    assert said.index(("external", s.double.fake.utterance)) < said.index(("agent", s.double.fake.spoken[-1])), said


@case(_called)
async def what_a_caller_asks_reaches_the_agent_and_its_answer_is_what_is_said(s: Subject) -> None:
    conversation = await s.hold(await s.ring())
    (turn,) = s.agent.turns
    assert turn.session == f"conversation-{conversation}" and s.double.fake.utterance in turn.body, turn
    assert s.double.fake.spoken[-1] == s.agent.answer_to(turn)


@case(_called)
async def a_second_call_from_the_same_person_is_a_second_conversation(s: Subject) -> None:
    first, second = await s.hold(await s.ring()), await s.hold(await s.ring())
    assert first and second and first != second
    assert len(await s.said_in(first)) == len(await s.said_in(second)), "one call's sentences landed in the other's"


@case(_called)
async def a_caller_who_is_not_allowed_is_refused_before_anything_is_said(s: Subject) -> None:
    s.source.allowed_senders = ["+10000000000"]
    assert await s.hold(await s.ring()) is None
    assert (s.agent.turns, s.double.fake.spoken, await s.rows("")) == ([], [], [])


@case(_called)
async def one_ring_delivered_twice_is_one_call(s: Subject) -> None:
    from flow_sdk.builtin.agent_calls import _CALLS, answer  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    call = await s.ring()
    answer(s.agent, s.source, call)
    answer(s.agent, s.source, call)
    conversation = await _CALLS[call.call_id]["task"]
    assert await s.hold(call) is None, "a ring that comes again after the call is over is not a call"
    assert len(s.agent.turns) == 1 and len(await Conversation.get_all({"channel_source_id": str(s.source.id)})) == 1
    assert len(await s.said_in(conversation)) == len(s.double.fake.spoken) + 3, "its opening, the question and its end"


@case(_live)
async def a_caller_who_talks_over_the_answer_leaves_both_sentences_whole(s: Subject) -> None:
    s.double.fake.talks_over = "And also for tomorrow please."
    said = await s.said_in(await s.hold(await s.ring()))
    assert said.count(("external", s.double.fake.talks_over)) == 1 and said.count(("agent", s.double.fake.spoken[-1])) == 1, said


@case(_live)
async def a_line_that_drops_while_the_agent_works_ends_its_conversation(s: Subject) -> None:
    from flow_sdk.builtin.agent_calls import CALL_ENDED  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    s.double.fake.drops = True
    conversation = await s.hold(await s.ring())
    assert (await s.said_in(conversation))[-1] == ("agent", CALL_ENDED) and len(s.agent.turns) == 1
    assert (await Conversation.get_one({"id": conversation})).ended_at is not None


@case(_live, stress=True)
async def an_agent_ends_the_call_once_everybody_has_finished_talking(s: Subject) -> None:
    """Its last words are heard whole, and so is a caller who is still talking; what its turn answers is not said."""
    from flow_sdk.builtin.agent_calls import CALL_ENDED  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import reconcile_source  # noqa: PLC0415

    s.agent.last_words, s.double.fake.talks_on = "Thanks for calling, goodbye!", "And give my regards to everybody there."
    conversation = await s.hold(await s.ring())
    await reconcile_source(str(s.source.id))  # a sent message is placed by the app's subscriber
    said = await s.said_in(conversation)
    assert said.count(("agent", s.agent.last_words)) == 1 and s.agent.last_words in s.double.fake.spoken, said
    assert said.count(("external", s.double.fake.talks_on)) == 1 and said[-1] == ("agent", CALL_ENDED), said
    assert not [text for _, text in said if text.startswith("Answer ")], said
    assert (await Conversation.get_one({"id": conversation})).ended_at is not None


@case(_called, stress=True)
async def several_calls_at_once_each_keep_their_own_words(s: Subject) -> None:
    calls = [await s.ring() for _ in range(8)]
    conversations = await asyncio.gather(*(s.hold(call) for call in calls))
    assert len(set(conversations)) == len(calls) == len(s.agent.turns)
    for turn in s.agent.turns:
        said = await s.said_in(turn.session.removeprefix("conversation-"))
        answers = [text for who, text in said if who == "agent" and text.startswith("Answer ")]
        assert answers == [s.agent.answer_to(turn)], said


__all__ = ["AnsweringAgent", "BURST", "CASES", "Case", "Subject", "case", "cases_for", "line"]
