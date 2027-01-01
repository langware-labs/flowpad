"""One read of one source, as the engine runs it (``flow_sdk/ingest/read_run.py``).

A read past its limit and a read a person stops end the same way: ``read_stopped``, transient health, the
lock free at once, nothing saved -- not even what a stuck thread hands back later. Every read, quiet ones
included, announces its stages and pages and writes one log line. A send past its limit is unknown, not refused.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.data_source import DataSource, SourceStatus
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.ingest import read_run
from flow_sdk.ingest.driver_runtime import DRIVERS
from flow_sdk.ingest.health import SourceHealth
from flow_sdk.ingest.sync import sync_source
from flow_sdk.schema.data_spec.data_driver_spec import DriverLimitsSpec
from flow_sdk.sources.families import MessageSource, RecordSource
from flow_sdk.sources.values.page import DataPage
from tests.utils.fake_source import scripted_provider

pytestmark = [
    pytest.mark.timeout(30),  # do not increase timeout without approval
    pytest.mark.usefixtures("fresh_user_scope"),
]

P = "read-runs"


def _limits(**kw) -> DriverLimitsSpec:
    """Limits under the manifest's 1s floor: a unit test never waits a real limit out."""
    return DriverLimitsSpec.model_construct(
        **{"read_seconds": None, "send_seconds": None, "concurrent_reads": None, "concurrent_sends": None, **kw}
    )


async def _source() -> DataSource:
    tag = uuid.uuid4().hex[:8]
    src = DataSource(name=f"read {tag}", provider=P, account_key=f"{tag}@read.test")
    await src.save()
    src.status = SourceStatus.ACTIVE.value
    await src.save_runtime()
    return src


async def _until(check) -> None:
    while not check():
        await asyncio.sleep(0.005)


def _stage(source_id: str) -> str:
    run = read_run.last_run(source_id)
    return run.stage.value if run is not None else ""


def _hang_fetch(monkeypatch, *, once: bool = False) -> None:
    """The channel's fetch never answers (only the first, with ``once``)."""
    cls = DRIVERS.get(P)._cls
    real = cls.fetch
    hung: list[bool] = []

    async def fetch(self, cursor=None, *, page_size=None, narrow=None):
        if not (once and hung):
            hung.append(True)
            await asyncio.Event().wait()
        return await real(self, cursor, page_size=page_size, narrow=narrow)

    monkeypatch.setattr(cls, "fetch", fetch)


def test_limits_come_from_the_source_then_the_driver_then_the_family():
    assert read_run.effective_limits(None, MessageSource).read_seconds == read_run.DEFAULT_READ_SECONDS
    assert read_run.effective_limits(DriverLimitsSpec(read_seconds=120), MessageSource).read_seconds == 120
    assert read_run.effective_limits(None, RecordSource).read_seconds is None  # no default outside messages
    driver = SimpleNamespace(limits=DriverLimitsSpec(read_seconds=120, concurrent_reads=2), cls=MessageSource)
    own = read_run.limits_for(SimpleNamespace(read_limit_seconds=5), driver)
    assert (own.read_seconds, own.concurrent_reads) == (5, 2)
    assert read_run.limits_for(SimpleNamespace(read_limit_seconds=None), driver).read_seconds == 120


async def test_a_read_past_its_limit_is_stopped_and_the_next_read_runs(monkeypatch):
    with scripted_provider(P, pages=[[{"key": "m1", "text": "hello"}]]):
        DRIVERS.get(P).limits = _limits(read_seconds=0.1)
        _hang_fetch(monkeypatch, once=True)
        src = await _source()

        first = await sync_source(src, trigger="pull")
        row = await DataSource.get_one({"id": src.id})
        run = read_run.last_run(src.id)
        second = await sync_source(src, trigger="pull")  # the lock is free and the cursor did not move

    assert first.created == 0
    assert (row.health, row.error_code) == (SourceHealth.TRANSIENT_ERROR.value, "read_stopped")
    assert "did not answer" in row.error_detail
    assert (run.stage.value, run.reason.value, run.stopped_in.value) == ("stopped", "timeout", "fetching")
    assert second.created == 1


async def test_a_stop_ends_a_stuck_thread_read_at_once_and_what_it_returns_later_is_never_saved(monkeypatch):
    """The RCA's case: a blocking call on a socket that never answers, nothing registered to free it."""
    release = threading.Event()
    with scripted_provider(P):
        cls = DRIVERS.get(P)._cls

        async def fetch(self, cursor=None, *, page_size=None, narrow=None):
            rows = await self._blocking(lambda: release.wait(10) and [{"key": "late", "text": "too late"}])
            return DataPage(items=tuple(self._item(m) for m in rows))

        monkeypatch.setattr(cls, "fetch", fetch)
        src = await _source()
        try:
            task = asyncio.create_task(sync_source(src, trigger="pull"))
            await _until(lambda: _stage(src.id) == "fetching")
            started = time.monotonic()
            assert read_run.stop(src.id) is True
            await task
            took = time.monotonic() - started
        finally:
            release.set()  # the abandoned thread returns its page now
        await asyncio.sleep(0.05)
        run = read_run.last_run(src.id)

    assert took < 0.5
    assert (run.stage.value, run.reason.value) == ("stopped", "user")
    assert await SourceItem.get_all({"data_source_id": src.id}) == []
    assert read_run.stop(src.id) is False  # nothing left to stop


async def test_a_read_past_the_drivers_slots_waits_queued_and_its_clock_starts_at_the_slot(monkeypatch):
    with scripted_provider(P):
        DRIVERS.get(P).limits = _limits(concurrent_reads=1)
        _hang_fetch(monkeypatch)
        a, b = await _source(), await _source()
        ta = asyncio.create_task(sync_source(a))
        await _until(lambda: _stage(a.id) == "fetching")
        tb = asyncio.create_task(sync_source(b))
        await _until(lambda: _stage(b.id) == "queued")
        queued = read_run.last_run(b.id)

        read_run.stop(a.id)
        await ta
        await _until(lambda: _stage(b.id) == "fetching")
        running = read_run.last_run(b.id)
        read_run.stop(b.id)
        await tb

    assert (queued.in_use, queued.started_at) == (1, None)
    assert running.started_at is not None


async def test_every_read_announces_its_stages_and_pages_and_logs_one_line(monkeypatch, caplog):
    seen: list[dict] = []
    monkeypatch.setattr(
        "flow_sdk.tags.emit_tag",
        lambda tag, target, data=None, ctx=None: seen.append(data) if tag == f"ingest.{P}.sync.progress" else None,
    )
    with caplog.at_level(logging.INFO, logger="flow_sdk.ingest.read_run"):
        with scripted_provider(P, pages=[[{"key": "m1", "text": "a"}, {"key": "m2", "text": "b"}]]):
            src = await _source()
            await sync_source(src, trigger="pull")
            await sync_source(src, trigger="schedule")  # a quiet read: nothing new, still one line

    first = [(e["stage"], e["page"], e["checked"]) for e in seen if e["run_id"] == seen[0]["run_id"]]
    assert first == [("connecting", 0, 0), ("fetching", 0, 0), ("fetching", 1, 2), ("saving", 1, 2), ("done", 1, 2)]
    assert seen[len(first) - 1]["result"]["created"] == 2
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[ingest] read ")]
    assert len(lines) == 2
    assert "trigger=pull" in lines[0] and "done created=2" in lines[0]
    assert "trigger=schedule" in lines[1] and "created=0" in lines[1]


async def test_a_send_past_its_limit_is_unknown_not_refused(monkeypatch):
    with scripted_provider(P):
        driver = DRIVERS.get(P)
        driver.limits = _limits(send_seconds=0.1)

        async def send(self, data):
            await asyncio.Event().wait()

        monkeypatch.setattr(driver._cls, "send", send)
        src = await _source()
        with pytest.raises(ValueError, match="may or may not have been sent"):
            await driver.send(src, thread_key="t1", to="someone@read.test", text="hi")


async def test_reads_and_sends_that_share_one_thing_take_turns(monkeypatch):
    """A driver names what its reads and sends share (a channel's browser tab): a send waits for the
    read that has it, and a read waits ``queued`` for the one before it."""
    with scripted_provider(P):
        driver = DRIVERS.get(P)
        monkeypatch.setattr(driver._cls, "takes_turns_on", classmethod(lambda cls, config: "the tab"), raising=False)
        _hang_fetch(monkeypatch)
        sent: list[str] = []

        async def send(self, data):
            sent.append(data.text)

        monkeypatch.setattr(driver._cls, "send", send)
        a, b = await _source(), await _source()
        reading = asyncio.create_task(sync_source(a))
        await _until(lambda: _stage(a.id) == "fetching")
        sending = asyncio.create_task(driver.send(a, thread_key="t1", to="someone@read.test", text="hi"))
        waiting = asyncio.create_task(sync_source(b))
        await _until(lambda: _stage(b.id) == "queued")
        assert sent == [], "the send waits for the read that has the tab"

        read_run.stop(a.id)
        await reading
        await _until(lambda: sent == ["hi"])
        read_run.stop(b.id)
        await asyncio.gather(sending, waiting, return_exceptions=True)


def _slow_fetch(monkeypatch, seconds: float) -> list[float]:
    """The channel's fetch answers, but only after ``seconds``: more work than one limit holds."""
    cls = DRIVERS.get(P)._cls
    real = cls.fetch
    limits: list[float] = []

    async def fetch(self, cursor=None, *, page_size=None, narrow=None):
        limits.append(read_run.current_run().limit_s)
        await asyncio.sleep(seconds)
        return await real(self, cursor, page_size=page_size, narrow=narrow)

    monkeypatch.setattr(cls, "fetch", fetch)
    return limits


async def test_a_read_that_needs_longer_than_its_limit_gets_longer_and_ends(monkeypatch):
    """A backlog bigger than one limit holds: the same read under the same limit would stop the same way for
    good, with nothing saved. Each stop in a row doubles the next read's limit, so it catches up."""
    with scripted_provider(P, pages=[[{"key": "m1", "text": "hello"}]]):
        DRIVERS.get(P).limits = _limits(read_seconds=0.1)
        limits = _slow_fetch(monkeypatch, 0.25)
        src = await _source()
        reports = []
        for _ in range(4):
            reports.append(await sync_source(src, trigger="pull"))
            if reports[-1].created:
                break
        row = await DataSource.get_one({"id": src.id})

    assert [r.created for r in reports] == [0, 0, 1], f"the third read holds the work (limits given: {limits})"
    assert limits == [0.1, 0.2, 0.4]
    assert (row.health, row.error_code, row.read_timeouts) == (SourceHealth.OK.value, None, 0)


async def test_a_read_that_never_fits_is_parked_instead_of_repeated_for_good(monkeypatch):
    """Past the longest limit a read is given, repeating it only spends: the channel is parked, saying so,
    and a person's Pull tries again from the first limit."""
    with scripted_provider(P, pages=[[{"key": "m1", "text": "hello"}]]):
        DRIVERS.get(P).limits = _limits(read_seconds=0.05)
        limits = _slow_fetch(monkeypatch, 5)
        src = await _source()
        healths = []
        for _ in range(read_run.READ_STOPS_BEFORE_PARK):
            await sync_source(src, trigger="pull")
            healths.append((await DataSource.get_one({"id": src.id})).health)
        row = await DataSource.get_one({"id": src.id})
        parked = (row.error_code, row.read_timeouts, row.is_due())
        await row._make_due()

    assert healths[:-1] == [SourceHealth.TRANSIENT_ERROR.value] * (read_run.READ_STOPS_BEFORE_PARK - 1)
    assert healths[-1] == SourceHealth.CONFIG_ERROR.value
    assert parked == ("read_too_long", read_run.READ_STOPS_BEFORE_PARK, False), "parked: no check reads it again by itself"
    assert limits == [0.05 * 2**n for n in range(read_run.READ_STOPS_BEFORE_PARK)]
    assert (row.read_timeouts, row.is_due()) == (0, True), "a Pull starts over from the first limit"


async def test_a_pull_between_two_stopped_reads_keeps_the_longer_limit(monkeypatch):
    """A person's Pull (and a find, which pulls) makes a stopped source due again: it must not hand the read
    its first limit back, or pulling by hand would be the one way to stay stuck."""
    with scripted_provider(P, pages=[[{"key": "m1", "text": "hello"}]]):
        DRIVERS.get(P).limits = _limits(read_seconds=0.1)
        limits = _slow_fetch(monkeypatch, 0.15)
        src = await _source()
        await sync_source(src, trigger="pull")
        row = await DataSource.get_one({"id": src.id})
        await row._make_due()
        await row.save_runtime()
        second = await sync_source(row, trigger="pull")

    assert (limits, second.created) == ([0.1, 0.2], 1)
