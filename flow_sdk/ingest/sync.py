"""One poll cycle for one DataSource.

A data source reads one stream. This asks the driver to traverse it from the row's position, hands
what came back to the ingestor or to reflection, then advances the position and stamps health. It
never touches provider APIs itself and never looks inside a cursor: ``DataSource.cursor`` is the
source's opaque string, ``manifest`` is the traversal's own diff bookkeeping, and both are carried
verbatim.

**Two properties this file exists to guarantee:**

*Records before cursor.* The position advances only after ``ingest_items`` (or reflection) has
returned. A crash costs a partial re-fetch — a digest-gate no-op — and can never open a gap.

*A failure is health, not an exception.* A failed pass leaves the position unadvanced and records
why on the row. The cadence is the retry rate — there is deliberately no sleep and no backoff
multiplier anywhere in this path.

*One limit, owned here.* The reading half of a cycle (who it reads as, the setup check, the
traversal) runs under the source's read limit and can be stopped (``read_run.ReadRun``); the
saving half (placing, write-back, the cursor) is ours and local, and is never cut short. A stopped
read is transient health ``read_stopped``: the lock is released at once and the next check reads
again, under twice the limit when the limit is what stopped it; after a few of those in a row the
source is parked (``_read_stopped``). A driver never holds a deadline of its own.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.ingest.driver_runtime import Pass, position_of
from flow_sdk.ingest.health import ACCESS_DENIED, SourceHealth, classify, stamp_error
from flow_sdk.ingest.ingest_on_tag import emit_sync_tag
from flow_sdk.ingest.ingestor import ingest_items
from flow_sdk.ingest.models import IngestMode, IngestReport
from flow_sdk.ingest.read_run import READ_STOPS_BEFORE_PARK, ReadRun, ReadStopped, current_run, enter, leave, limits_for, turn_for
from flow_sdk.ingest.reflect import get_reflector, keep_out_of_git, reflect_refs
from flow_sdk.ingest.write_back import write_back
from flow_sdk.schema.data_spec.read_progress_spec import ReadStage, StopReason
from flow_sdk.sources.errors import SignInRefused, SourceUnavailable
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry

logger = logging.getLogger(__name__)


#: One cycle per source at a time, whoever asks: the poller's tick claims a slot (and skips a busy source),
#: but "Sync now" and a reply's expect call this directly — two cycles of one source race each other's
#: cursor, cache index and write-back (found live: every file of a new row written to Drive twice).
#: Weak-valued (``stream_inbox/_locks``): a source's lock lives only while a cycle holds or awaits it.
_CYCLES = new_registry()


async def sync_source(source: DataSource, *, now: Optional[datetime] = None, trigger: str = "schedule") -> IngestReport:
    """Run one cycle. Never raises: a failure is recorded as health, not thrown. A second call for the same
    source waits for the running one, then runs against what it left.

    ``trigger`` says what started it (``schedule`` | ``attention`` | ``pull`` | ``change`` | ``reply``):
    it rides the run's progress and its log line."""
    async with keyed_loop_lock(_CYCLES, str(source.id)):
        run = ReadRun(source, trigger=trigger)
        token = enter(run)
        report: Optional[IngestReport] = None
        try:
            report = await _sync_source(source, run, now=now)
        finally:
            leave(token)
            run.end(report)
    # After the cycle, which an answer for a whole series starts again.
    if source.held_answers and source.health == SourceHealth.OK.value:
        await source.send_held_answers()
    return report


async def _sync_source(source: DataSource, run: ReadRun, *, now: Optional[datetime] = None) -> IngestReport:
    await source.reload_runtime()  # the caller's copy may be from before a read this one waited for
    now = now or datetime.now(timezone.utc)
    report = IngestReport()

    stype = await DataDriver.find(source.provider)
    if stype is None:
        await _fail_source(source, "unknown_provider", f"no source type registered for {source.provider!r}", now)
        return report

    if not await source.capabilities_ready():
        await _fail_source(source, "capability_unavailable", f"requires {', '.join(source.required_capabilities)}", now)
        return report

    # A source that hosts datasets holds their rows, not a feed: the datasets read and write it themselves
    # (datasets/stores.py), so a poll only proves it is still set up -- nothing is fetched or ingested.
    run.set_limits(limits_for(source, stype), turn_for(source, stype))
    if hosted := await source.datasets():
        return await _verify_only(source, stype, report, now, hosted)

    # `reflect` is a property of the SOURCE, knowable before any I/O: a reflecting source has no
    # record destination, and with a mode that has no reflector its files would be dropped while
    # the cursor advanced past them.
    if stype.is_object and get_reflector(source.reflect) is None:
        await _fail_source(source, "reflect_mode", f"reflect={source.reflect!r} cannot place files; pick a filesystem mode", now)
        return report
    # The local copy is kept out of git BEFORE anything lands in it: a target git tracks refuses the
    # run here, so the cursor never moves past files that were not placed.
    if stype.is_object and (refused := await asyncio.to_thread(keep_out_of_git, source)):
        await _fail_source(source, *refused, now)
        return report

    # The type owns the ontology kind and the channel; the row caches both so the badge and the
    # thread key read them, and a row written before a field existed self-heals on its next poll.
    if stype.kind and source.kind != stype.kind:
        source.kind = stype.kind
    channel = stype.channel_for(source) or stype.provider
    if channel and source.channel != channel:
        source.channel = channel

    emit_sync_tag(source.provider, source.id, "started")
    source.last_attempted_at = now
    try:
        found = await run.read(lambda: _read(source, stype, now))
        if found is None:
            # The provider answered (no): an earlier "did not answer" is no longer true. The row says setup.
            if source.health == SourceHealth.TRANSIENT_ERROR.value:
                source.health, source.error_code, source.error_detail = SourceHealth.OK.value, None, None
                source.consecutive_failures = source.read_timeouts = 0
                await source.save_runtime()
            emit_sync_tag(source.provider, source.id, "completed", report=report)
            return report
        run.update(stage=ReadStage.SAVING)
        placed = await _place(source, found)
        # The other direction, same pass: local edits of a `copy` source go back (generic; None when the
        # source does not write back). A held or refused file is a person's to resolve, said on the card.
        written = await write_back(source)
    except ReadStopped as stopped:
        await _read_stopped(source, stopped, now)
        emit_sync_tag(source.provider, source.id, "completed", report=report)
        return report
    except Exception as exc:  # noqa: BLE001 — classified, recorded, never re-raised
        await record_failure(source, exc, now)
        emit_sync_tag(source.provider, source.id, "completed", report=report)
        return report
    if placed is not None:
        report.outcomes.extend(placed.outcomes)
        report.removed += placed.removed

    # Idle and clean: nothing arrived, the position did not move and the row already reads healthy,
    # so the steady state is one request and zero writes per tick (the poller stamped the next poll).
    idle = found.unchanged and found.cursor == source.cursor and (found.manifest or {}) == (source.manifest or {})
    clean = source.health == SourceHealth.OK.value and not source.error_code and not source.consecutive_failures
    # Waiting on a person, not broken: the source keeps polling and its card says what to resolve.
    waiting = ("write_back_held", written.sentence()) if written is not None and written.needs_a_person else (None, None)
    if idle and clean and waiting[0] is None:
        source.schedule_next(now)
        emit_sync_tag(source.provider, source.id, "completed", report=report)
        return report

    source.cursor = found.cursor
    source.manifest = found.manifest or {}
    if found.high_water:
        source.high_water = found.high_water
    source.last_synced_at = now
    _stamp_source(source, SourceHealth.OK, *waiting, now)
    await source.save_runtime()
    emit_sync_tag(source.provider, source.id, "completed", report=report)
    return report


async def _read(source: DataSource, stype, now: datetime) -> Optional[Pass]:
    """The reading half of a cycle -- everything that waits on the outside system. None: a push-only
    source whose setup check answered "not ready" (nothing to place)."""
    # Who it reads as first: the records this pass lands must tell our own posts from a stranger's.
    await stype.identify(source)
    if stype.push_only and stype.has_setup:
        # Nothing to fetch, so the poll proves the delivery path instead: the same verify as the Verify button.
        # Not set up any more moves the source to setup (the scheduler polls active sources only); a provider
        # that cannot answer raises, a failed poll like any other.
        verdict = await source.verify()
        if verdict.get("transient"):
            raise SourceUnavailable(str(verdict.get("detail") or ""))
        if not verdict.get("ready"):
            return None
    return await stype.traverse(source, position_of(source, now))


async def _verify_only(source: DataSource, stype, report: IngestReport, now: datetime, hosted: list) -> IngestReport:
    """One poll of a source that hosts datasets: its setup check, stamped like any run's ending."""
    emit_sync_tag(source.provider, source.id, "started")
    source.last_attempted_at = now
    try:
        if stype.has_setup:
            verdict = await current_run().read(lambda: source.verify(hosted)) if current_run() else await source.verify(hosted)
            if verdict.get("transient"):
                raise SourceUnavailable(str(verdict.get("detail") or ""))
            if not verdict.get("ready"):   # verify moved the row to setup and said why
                emit_sync_tag(source.provider, source.id, "completed", report=report)
                return report
    except ReadStopped as stopped:
        await _read_stopped(source, stopped, now)
        emit_sync_tag(source.provider, source.id, "completed", report=report)
        return report
    except Exception as exc:  # noqa: BLE001 — classified, recorded, never re-raised
        await record_failure(source, exc, now)
        emit_sync_tag(source.provider, source.id, "completed", report=report)
        return report
    source.last_synced_at = now
    _stamp_source(source, SourceHealth.OK, None, None, now)
    await source.save_runtime()
    emit_sync_tag(source.provider, source.id, "completed", report=report)
    return report


async def read_older(source: DataSource, before: datetime, page_size: int) -> tuple[int, bool]:
    """One page of ``source``'s messages older than ``before`` into the store — ``(how many arrived, exhausted)``.

    The on-demand step back a paged list takes past its oldest held row; never a backfill. The row's cursor,
    manifest and window are untouched (the forward sync owns them), and nothing is dropped. A source that
    cannot read backwards answers ``(0, True)``: what is held is all there is."""
    stype = await DataDriver.find(source.provider)
    if stype is None or not stype.cls.pages_backward:
        return 0, True
    run = ReadRun(source, trigger="older", register=False)
    run.set_limits(limits_for(source, stype), turn_for(source, stype))
    token = enter(run)
    try:
        found = await run.read(lambda: stype.read_before(source, before, page_size))
    finally:
        leave(token)
    # Only the placing shares the forward cycle's lock: the read touches no position, so a slow provider
    # never holds up that source's sync.
    async with keyed_loop_lock(_CYCLES, str(source.id)):
        await _place(source, found)
    return len(found.items), len(found.items) < page_size


async def _place(source: DataSource, found: Pass) -> Optional[IngestReport]:
    """Put a traversal's payload where the SOURCE says it goes; the report, if any.

    A payload lands EITHER in the graph as a record or on disk as an asset, never both.
    `ingest_items` stays the single chokepoint for SourceItem writes — reflection is a second
    destination beside it, not a branch inside it. Which one is the SOURCE's choice (`reflect`).
    """
    if found.unchanged:
        return None
    report = None
    if found.items:
        report = await ingest_items(found.items, mode=IngestMode.for_run(item_count=len(found.items)))
    if found.refs or found.tombstones:
        # `sync_source` refused the run before traversing if this source cannot place files, so a
        # reflector exists here.
        await reflect_refs(source, found.refs, found.tombstones, found.renames)
    if found.listed is not None:
        removed = await _drop_gone(source, found.listed)
        if removed:
            report = report or IngestReport()
            report.removed = removed
    if found.reactions:
        # After the records: a reaction in the same page as its message lands on that message.
        from flow_sdk.stream_inbox.reactions import apply_reactions  # noqa: PLC0415

        await apply_reactions(source, found.reactions)
    if found.reads:
        from flow_sdk.stream_inbox.reads import apply_reads  # noqa: PLC0415

        await apply_reads(source, found.reads)
    if found.archives:
        from flow_sdk.stream_inbox.archives import apply_archives  # noqa: PLC0415

        await apply_archives(source, found.archives)
    if found.removed:
        removed = await _drop_removed(source, found.removed)
        if removed:
            report = report or IngestReport()
            report.removed += removed
    return report


async def _drop_removed(source: DataSource, origins: list) -> int:
    """Remove the stored messages the source says were deleted in the outside system, each with its
    place in the stream inbox. An origin this source never stored (mail deleted before it was read,
    mail of another folder) is nothing to remove. Returns how many went."""
    from flow_sdk.stream_inbox.reactions import _target  # noqa: PLC0415

    held = {str(item.id): item for origin in origins if (item := await _target(source, origin)) is not None}
    if await DataSource.drop_records(list(held.values())):
        logger.info("[ingest] %s/%s: %d message(s) deleted in the outside system, removed",
                    source.provider, source.name or source.account_key, len(held))
    return len(held)


async def _drop_gone(source: DataSource, listed: frozenset) -> int:
    """Remove this source's stored records that the outside system no longer has -- ``listed`` is its
    whole collection, proven by the pass (``Pass.listed``). Returns how many went.

    An EMPTY listing is as much proof as any other: the pass read the collection from start to end
    without an error (an outage raises and is classified by ``sync_source``; it never reaches here),
    so a collection that answers "no rows" has none, and the last record goes like the others. A
    source that cannot tell "no rows" from "no answer" must raise, not list nothing."""
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

    stored = await SourceItem.get_all({"data_source_id": str(source.id)}) or []
    gone = [item for item in stored if item.external_id not in listed]
    if not gone:
        return 0
    for item in gone:
        await item.delete()
    logger.info("[ingest] %s/%s: %d record(s) gone in the outside system, removed",
                source.provider, source.name or source.account_key, len(gone))
    return len(gone)


async def _read_stopped(source: DataSource, stopped: ReadStopped, now: datetime) -> None:
    """One stopped read, recorded. Transient: the next check reads again, under twice the limit when the limit
    is what stopped it. After ``READ_STOPS_BEFORE_PARK`` of those in a row the source is parked: a read that
    fits no limit saves nothing however often it is repeated, and each repeat spends a whole run."""
    source.consecutive_failures = (source.consecutive_failures or 0) + 1
    if stopped.reason == StopReason.TIMEOUT:
        source.read_timeouts = (source.read_timeouts or 0) + 1
        if source.read_timeouts >= READ_STOPS_BEFORE_PARK:
            detail = (f"{stopped.sentence}, {source.read_timeouts} times in a row, each with a longer limit: "
                      "it stopped trying. Pull to try again")
            await _fail_source(source, "read_too_long", detail, now)
            return
    await _fail_source(source, "read_stopped", stopped.sentence, now, health=SourceHealth.TRANSIENT_ERROR)


async def _fail_source(
    source: DataSource,
    code: str,
    detail: str,
    now: datetime,
    *,
    health: SourceHealth = SourceHealth.CONFIG_ERROR,
) -> None:
    """Record a failure. Defaults to CONFIG_ERROR — the callers that name a cause a person has to fix —
    while a traversal's own failure passes its classified health, so one network blip never parks."""
    _stamp_source(source, health, code, detail, now)
    if (run := current_run()) is not None:
        run.fail(code, detail)
    emit_sync_tag(source.provider, source.id, "failed", error_code=code, error_detail=detail)
    await source.save_runtime()


async def record_failure(source: DataSource, exc: BaseException, now: datetime) -> None:
    """A run's failure, classified. A refused sign-in is no error to retry: the source goes back to setup,
    holding the typed need (which connection, which group, the scopes it lacks), so one Reconnect fixes it."""
    health, code, detail = classify(exc)
    source.consecutive_failures = (source.consecutive_failures or 0) + 1
    if isinstance(exc, SignInRefused):
        source.sign_in_refused(exc)
        code = ACCESS_DENIED  # what setup asks a refused source's sign-in again by (``project_setup._refused``)
    await _fail_source(source, code, detail, now, health=health)


def _stamp_source(source: DataSource, health: SourceHealth, code: Optional[str], detail: Optional[str], now: datetime) -> None:
    """The source row's verdict fields, written in ONE place — both endings of a run stamp them."""
    if health is SourceHealth.OK:
        source.consecutive_failures = source.read_timeouts = 0
    source.health = health.value
    stamp_error(source, code, detail)
    source.schedule_next(now)


__all__ = ["record_failure", "sync_source"]
