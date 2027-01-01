"""The behavior and stress cases every event channel (calendar) passes, chosen by its ``capabilities`` value.

As ``channel_suite`` is for messages: each case drives a real ``DataSource`` of the calendar through the
application's own ingestion against the calendar's ``EventDouble``, and reads the entries it left. A calendar's
author runs the same cases: ``cases_for(cls.capabilities)``, then ``await case.run(subject)`` on
``connected(double, EventSubject)``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from flow_sdk.ingest.channel_suite import BURST
from flow_sdk.ingest.suite import Cases, Subject
from flow_sdk.sources.capabilities import EventCapabilitiesSpec, Seen
from flow_sdk.sources.testing.double import CallingOff, EventDouble, Moving, Outside, Removing, Repeating, Taking
from flow_sdk.sources.values.items import CalendarAnswer, CalendarStatus


class EventSubject(Subject):
    """One saved, active calendar and the double it reads."""

    double: EventDouble
    capabilities: EventCapabilitiesSpec

    async def entries(self) -> dict[str, Any]:
        """What Flowpad holds of the calendar: each row by its event's id."""
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

        rows = await SourceItem.get_all({"data_source_id": str(self.source.id)})
        held = {str(r.external_id): r for r in rows}
        assert len(held) == len(rows), f"{len(rows) - len(held)} events are held twice"
        return held

    async def after(self, *happened: dict) -> dict[str, Any]:
        """``entries`` once what ``happened`` reached us: one pass, after the calendar's own door for each if it has one."""
        from flow_sdk.ingest.sync import sync_source  # noqa: PLC0415

        if isinstance(self.double, Taking):
            for one in happened:
                await self.double.take(self.source, one)
        await sync_source(self.source)
        return await self.entries()


CASES = Cases()
case, cases_for = CASES.case, CASES.chosen


def _any(_caps: EventCapabilitiesSpec) -> bool:
    return True


def _outside(caps: EventCapabilitiesSpec) -> bool:
    """The calendar is at a provider, not Flowpad's own."""
    return not caps.own_events


def _soon(**ahead: float) -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0) + timedelta(**(ahead or {"days": 1}))


@case(_any)
async def an_event_is_one_entry_however_often_it_is_read(s: EventSubject) -> None:
    start = _soon()
    own, invited = s.double.add("Focus time", start), s.double.invite("Design review", start)
    await s.after(own, invited)
    held = await s.after(own, invited)
    assert set(held) == {own["external_id"], invited["external_id"]}
    mine, theirs = held[own["external_id"]].data, held[invited["external_id"]].data
    assert (mine.title, mine.start, mine.end, mine.my_answer) == ("Focus time", start, start + timedelta(hours=1), None)
    assert (theirs.title, theirs.my_answer) == ("Design review", CalendarAnswer.NONE), "an invitation waits for an answer"
    assert theirs.organizer.address == s.double.organizer and not theirs.organizer.me
    assert [p.me for p in theirs.attendees].count(True) == 1, "the invited person is known among the people on it"


@case(_any)
async def an_all_day_event_keeps_its_date(s: EventSubject) -> None:
    day = _soon(days=3).replace(hour=0, minute=0, second=0)
    made = s.double.add("Offsite", day, all_day=True)
    entry = (await s.after(made))[made["external_id"]].data
    assert (entry.all_day, entry.start, entry.end) == (True, day, day + timedelta(days=1)), "dates, at UTC midnight"


@case(lambda c: c.edits is not Seen.NEVER)
async def an_event_moved_and_renamed_stays_the_same_entry(s: EventSubject) -> None:
    moving = s.needs(Moving)
    invited = s.double.invite("Design review", _soon())
    id = invited["external_id"]
    before = (await s.after(invited))[id]
    if s.capabilities.answers:
        await s.source.answer_item(str(before.id), "accepted")
    later = _soon(days=2)
    held = await s.after(moving.change(id, title="Design review, part 2", start=later))
    assert set(held) == {id} and held[id].id == before.id
    assert (held[id].data.title, held[id].data.start) == ("Design review, part 2", later)


@case(lambda c: c.deletes is not Seen.NEVER)
async def an_event_removed_at_the_provider_leaves(s: EventSubject) -> None:
    kept, gone = s.double.add("Kept", _soon()), s.double.add("Gone", _soon())
    assert len(await s.after(kept, gone)) == 2
    s.needs(Removing).remove(gone["external_id"])
    assert set(await s.after()) == {kept["external_id"]}


@case(lambda c: c.cancelled)
async def a_meeting_called_off_stays_and_says_so(s: EventSubject) -> None:
    invited = s.double.invite("Design review", _soon())
    id = invited["external_id"]
    before = (await s.after(invited))[id]
    held = await s.after(s.needs(CallingOff).call_off(id))
    assert set(held) == {id} and (held[id].id, held[id].data.status) == (before.id, CalendarStatus.CANCELLED)
    if s.capabilities.answers:
        await _refused(s, before)


@case(lambda c: c.repeats)
async def every_occurrence_is_an_entry_and_a_moved_one_stays_itself(s: EventSubject) -> None:
    start = _soon()
    made = s.needs(Repeating).repeat("Stand-up", start, 4)
    held = await s.after(made)
    assert set(held) == set(made["occurrences"]) and {r.data.series for r in held.values()} == {made["external_id"]}
    assert sorted(r.data.start for r in held.values()) == [start + timedelta(days=n) for n in range(4)]
    third, moved_to = made["occurrences"][2], start + timedelta(days=2, hours=3)
    after = await s.after(s.needs(Moving).change(third, start=moved_to))
    assert {k: r.id for k, r in after.items()} == {k: r.id for k, r in held.items()}
    assert after[third].data.start == moved_to


@case(lambda c: c.answers)
async def an_answer_is_kept_and_reaches_the_organizer(s: EventSubject) -> None:
    invited = {a: s.double.invite(f"To answer {a.value}", _soon()) for a in (CalendarAnswer.MAYBE, CalendarAnswer.ACCEPTED, CalendarAnswer.DECLINED)}
    before = await s.after(*invited.values())
    for answer, one in invited.items():
        await s.source.answer_item(str(before[one["external_id"]].id), answer.value)
    now, later = await s.entries(), await s.after()
    for answer, id in ((a, one["external_id"]) for a, one in invited.items()):
        assert now[id].id == before[id].id and now[id].data.my_answer is answer, "the answer shows at once"
        if _outside(s.capabilities):
            assert s.needs(Outside).told(id) == answer
        if id in later or answer is not CalendarAnswer.DECLINED:  # a provider may take a declined meeting off the calendar
            assert later[id].data == now[id].data, "what is stored at once is what the next pass reads"


@case(lambda c: c.answers and c.repeats)
async def an_answer_is_one_occurrences_or_the_whole_series(s: EventSubject) -> None:
    made = s.needs(Repeating).repeat("Stand-up", _soon(), 4, invited=True)
    first, *rest = made["occurrences"]
    held = await s.after(made)
    await s.source.answer_item(str(held[first].id), "maybe")
    alone = await s.entries()
    assert [alone[id].data.my_answer for id in rest] == [CalendarAnswer.NONE] * 3, "an answer for one occurrence is its alone"
    await s.source.answer_item(str(held[first].id), "accepted", whole_series=True)
    now, later = await s.entries(), await s.after()
    assert {id: r.id for id, r in now.items()} == {id: r.id for id, r in held.items()}
    assert {r.data.my_answer for r in now.values()} == {CalendarAnswer.ACCEPTED}, "every occurrence says it at once"
    assert s.needs(Outside).told(made["external_id"]) == CalendarAnswer.ACCEPTED, "the series was answered, not each day"
    assert {id: r.data for id, r in later.items()} == {id: r.data for id, r in now.items()}


async def _refused(s: EventSubject, row: Any) -> None:
    from flow_sdk.sources.errors import SourceError  # noqa: PLC0415

    try:
        await s.source.answer_item(str(row.id), "accepted")
    except SourceError:
        assert not _outside(s.capabilities) or s.needs(Outside).told(str(row.external_id)) == "", "refused, yet written"
        return
    raise AssertionError("an event with nothing to answer took an answer")


@case(lambda c: c.answers)
async def an_event_nobody_invited_you_to_is_refused_before_anything_is_written(s: EventSubject) -> None:
    own = s.double.add("Focus time", _soon())
    await _refused(s, (await s.after(own))[own["external_id"]])


@case(_outside)
async def a_failed_read_loses_nothing_and_does_not_park_the_source(s: EventSubject) -> None:
    from flow_sdk.builtin.data_source import DataSource, SourceStatus  # noqa: PLC0415

    provider = s.needs(Outside)
    held = await s.after(*[s.double.add(f"Meeting {n}", _soon(days=n + 1)) for n in range(5)])
    provider.page = 2
    for status, page in ((503, 0), (429, 0), (503, 1), (500, 2)):  # an outage in the middle is not a shorter calendar
        provider.fail_on_page(status, page)
        assert set(await s.after()) == set(held), f"HTTP {status} on page {page + 1} removed entries"
    assert set(await s.after()) == set(held)
    row = await DataSource.get_by_id(str(s.source.id))
    assert row.status == SourceStatus.ACTIVE.value, f"a provider failure parked the source: {row.status} ({row.setup_detail})"


@case(_any, stress=True)
async def a_burst_of_invitations_is_one_entry_each(s: EventSubject) -> None:
    if _outside(s.capabilities):
        s.needs(Outside).page = BURST // 7
    invited = [s.double.invite(f"Meeting {n}", _soon(hours=n + 1)) for n in range(BURST)]
    held = await s.after(*invited)
    assert {r.data.title for r in held.values()} == {f"Meeting {n}" for n in range(BURST)} and len(held) == BURST


@case(lambda c: _outside(c) and c.edits is not Seen.NEVER and c.deletes is not Seen.NEVER, stress=True)
async def many_changes_between_two_passes_all_show(s: EventSubject) -> None:
    provider = s.needs(Outside)
    provider.page = 7
    ids = [s.double.invite(f"Meeting {n}", _soon(hours=n + 1))["external_id"] for n in range(90)]
    before = await s.after()
    moved_to = _soon(days=20)
    for id in ids[:30]:
        s.needs(Moving).change(id, start=moved_to)
    for id in ids[30:60]:
        s.needs(Removing).remove(id)
    fresh = [s.double.invite(f"Fresh {n}", _soon(hours=n + 1))["external_id"] for n in range(30)]
    after = await s.after()
    assert set(after) == {*ids[:30], *ids[60:], *fresh}
    assert {after[id].data.start for id in ids[:30]} == {moved_to}
    assert all(after[id].id == before[id].id for id in (*ids[:30], *ids[60:])), "an event kept keeps its row"


__all__ = ["CASES", "EventSubject", "case", "cases_for"]
