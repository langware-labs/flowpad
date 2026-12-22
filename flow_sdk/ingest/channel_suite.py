"""The behavior and stress cases every message channel passes, chosen by its ``capabilities`` value.

Each case drives a real ``DataSource`` of the channel through the application's own ingestion (a poll pass, or
the push chokepoint) against the channel's ``ChannelDouble``, and reads what landed as ``SourceItem`` rows. A
channel's author runs the same cases: ``cases_for(cls)``, then ``await case.run(Subject(...))``.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from flow_sdk.sources.capabilities import Arrival, Calls, ChannelCapabilitiesSpec, Threads
from flow_sdk.sources.testing.double import ChannelDouble, Failing, Taking

#: Messages in a burst: more than one page on every channel (the largest shipped page is 100). Sized to what the
#: application really does per message once the StreamInbox projection is on (about 0.2 s to place one in its conversation),
#: so the case holds its cap whether or not an earlier test turned that projection on.
BURST = 120


@dataclass
class Subject:
    """One saved, active source of the channel and the double it reads."""

    source: Any
    double: ChannelDouble
    capabilities: ChannelCapabilitiesSpec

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
    """Written messages reach us (a line people call is rung, not written to: ``test_voice_channel_matrix``)."""
    return caps.calls is Calls.NONE and bool(caps.arrival & {Arrival.POLL, Arrival.PUSH})


def _polls(caps: ChannelCapabilitiesSpec) -> bool:
    return caps.calls is Calls.NONE and Arrival.POLL in caps.arrival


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


__all__ = ["BURST", "CASES", "Case", "Subject", "case", "cases_for"]
