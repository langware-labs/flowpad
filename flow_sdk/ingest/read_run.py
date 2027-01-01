"""One read (and one send) of one source, as the engine runs it: its limit, its stop, its progress.

Every driver's read is the same thing to the engine, whatever it reaches -- an IMAP mailbox, a REST
API, the hub, a Claude worker in a browser. This module owns the parts no driver may hold itself:

* **The limit.** A read may take ``limits.read_seconds`` (the driver's ``data_driver.json``; a
  message channel's default is ``DEFAULT_READ_SECONDS``; a source's ``read_limit_seconds``
  overrides it), twice as long after each stop in a row (``limits_for``). Its clock starts when the
  read gets a slot, not while it waits for one.
* **The stop.** Passing the limit and a person's Stop are ONE stop: the read is cancelled and the
  engine stops waiting for it at once. Its lock is released and the cursor does not move. Anything
  the abandoned read still returns is never placed -- placing happens only on the cycle's own path.
  A driver cooperates by freeing what it holds (``sources.base.on_stop``, a ``finally``), never by
  holding a deadline of its own.
* **The slots.** ``limits.concurrent_reads`` / ``concurrent_sends`` cap how many of a driver's
  reads or sends run at once, across every source; a read past the cap waits in ``queued``.
* **The turns.** A driver whose reads and sends share one thing only one can use at a time (a channel's
  browser tab) names it (``Source.takes_turns_on``); the engine runs those one at a time, a read
  waiting in ``queued`` and a send waiting for its turn.
* **The progress.** ``ingest.<provider>.sync.progress`` (target ``data_source:<id>``) carries the
  run's ``ReadProgressSpec`` on every stage and page; the last run of each source stays here, so a
  page opened later can say how it ended. Nothing of it is written to the database: a quiet read
  stays at zero writes.
* **The log line.** One per read, quiet reads included: ``[ingest] read <provider>/<name> ...``.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
import weakref
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, Awaitable, Callable, Optional, TypeVar

from flow_sdk.schema.data_spec.data_driver_spec import DriverLimitsSpec
from flow_sdk.schema.data_spec.read_progress_spec import (
    FINISHED,
    ReadProgressSpec,
    ReadResultSpec,
    ReadStage,
    StopReason,
)
from flow_sdk.sources.base import read_context
from flow_sdk.sources.errors import OutcomeUnknown
from flow_sdk.utils.loop_locks import keyed_loop_lock, new_registry

if TYPE_CHECKING:
    from flow_sdk.ingest.models import IngestReport

logger = logging.getLogger(__name__)

T = TypeVar("T")

#: A message channel's read and send limits when its driver declares none (seconds). Any other family
#: (files, records) has no default: it reads until it declares one.
DEFAULT_READ_SECONDS = 30
DEFAULT_SEND_SECONDS = 30
#: How long a stopped read or send is given to free what it holds before the engine stops waiting for it.
STOP_GRACE_SECONDS = 2


# ── limits ─────────────────────────────────────────────────────────────────────


def effective_limits(declared: Optional[DriverLimitsSpec], source_cls: Any) -> DriverLimitsSpec:
    """A driver's limits as the engine applies them: what its manifest declares, the family's default
    for what it does not."""
    from flow_sdk.sources.families import MessageSource  # noqa: PLC0415

    declared = declared or DriverLimitsSpec()
    message = isinstance(source_cls, type) and issubclass(source_cls, MessageSource)
    return declared.model_copy(
        update={
            "read_seconds": declared.read_seconds or (DEFAULT_READ_SECONDS if message else None),
            "send_seconds": declared.send_seconds or (DEFAULT_SEND_SECONDS if message else None),
        }
    )


#: Reads in a row that their limit may stop before the source is parked. Each stop doubles the next limit
#: (a 2:00 read ends at 16:00), so a backlog bigger than one limit is caught up, and one that fits no limit
#: stops being repeated.
READ_STOPS_BEFORE_PARK = 4


def limits_for(source: Any, driver: Any) -> DriverLimitsSpec:
    """The limits one source runs under: its own ``read_limit_seconds``, else its driver's; doubled for every
    read in a row that the limit stopped (``read_timeouts``). The same read under the same limit stops the
    same way with nothing saved, so the cursor never moves: it has to get longer, or end."""
    limits = effective_limits(getattr(driver, "limits", None), getattr(driver, "cls", None))
    own = getattr(source, "read_limit_seconds", None)
    seconds = int(own) if own else limits.read_seconds
    stops = min(int(getattr(source, "read_timeouts", 0) or 0), READ_STOPS_BEFORE_PARK - 1)
    return limits.model_copy(update={"read_seconds": seconds and seconds * 2**stops})


# ── slots ──────────────────────────────────────────────────────────────────────


class _Pool:
    def __init__(self, size: int) -> None:
        self.gate = asyncio.Semaphore(size)
        self.in_use = 0


#: One pool per (event loop, driver, read|send): a Semaphore binds to the loop that first waits on it.
_POOLS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, str, int], _Pool]]" = (
    weakref.WeakKeyDictionary()
)


def _pool(provider: str, lane: str, size: Optional[int]) -> Optional[_Pool]:
    if not size:
        return None
    pools = _POOLS.setdefault(asyncio.get_running_loop(), {})
    return pools.setdefault((provider, lane, size), _Pool(size))


#: The locks of ``Source.takes_turns_on``: one per (event loop, driver, what is shared).
_TURNS = new_registry()


def turn_for(source: Any, driver: Any) -> Optional[asyncio.Lock]:
    """The lock this source's reads and sends take turns on; None when its driver shares nothing."""
    cls = getattr(driver, "cls", None)
    shared = cls.takes_turns_on(getattr(source, "config", None) or {}) if cls is not None else ""
    return keyed_loop_lock(_TURNS, f"{getattr(driver, 'provider', '')}:{shared}") if shared else None


# ── the run ────────────────────────────────────────────────────────────────────


class ReadStopped(Exception):
    """A read the engine stopped -- past its limit, or by a person. Recorded as transient health
    ``read_stopped``, so the next check reads again; past ``READ_STOPS_BEFORE_PARK`` limits in a row the
    source is parked as ``read_too_long``."""

    def __init__(self, reason: StopReason, stage: ReadStage, limit_s: Optional[int]) -> None:
        self.reason, self.stage, self.limit_s = reason, stage, limit_s
        super().__init__(self.sentence)

    @property
    def sentence(self) -> str:
        where = f"while {self.stage.value}"
        if self.reason == StopReason.USER:
            return f"stopped by you {where}; nothing saved"
        return f"did not answer in {_clock(self.limit_s)} ({where}); nothing saved"


def _clock(seconds: Optional[int]) -> str:
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


#: The last run of each source, by source id: the running one, or how the last one ended.
_RUNS: dict[str, "ReadRun"] = {}


class ReadRun:
    """One cycle of one source. Mutable while it runs; ``value()`` is its ``ReadProgressSpec``."""

    def __init__(self, source: Any, *, trigger: str, register: bool = True) -> None:
        self.source_id = str(source.id)
        self.provider = str(getattr(source, "provider", "") or "")
        self.name = str(getattr(source, "name", "") or getattr(source, "account_key", "") or self.source_id[:8])
        self.run_id = uuid.uuid4().hex
        self.trigger = trigger
        self.stage = ReadStage.CONNECTING
        self.limit_s: Optional[int] = None
        self.concurrent: Optional[int] = None
        self.turn: Optional[asyncio.Lock] = None
        self.page = 0
        self.checked = 0
        self.in_use = 0
        self.worker_id: Optional[str] = None
        self.result: Optional[ReadResultSpec] = None
        self.reason: Optional[StopReason] = None
        self.stopped_in: Optional[ReadStage] = None
        self.error_code: Optional[str] = None
        self.error_detail: Optional[str] = None
        self.created_at = _now()
        self.started_at: Optional[datetime] = None
        self.ended_at: Optional[datetime] = None
        self._stop_asked: Optional[StopReason] = None
        self._wake: Optional[asyncio.Event] = None
        #: True from the moment the engine cancels the read: ``_blocking`` then frees and abandons its thread.
        self.stopping = False
        self._register = register
        if register:
            _RUNS[self.source_id] = self

    # ── state ──
    @property
    def finished(self) -> bool:
        return self.stage in FINISHED

    def value(self) -> ReadProgressSpec:
        seconds = (self.ended_at - (self.started_at or self.created_at)).total_seconds() if self.ended_at else None
        return ReadProgressSpec(
            source_id=self.source_id,
            provider=self.provider,
            run_id=self.run_id,
            trigger=self.trigger,
            stage=self.stage,
            started_at=self.started_at.isoformat() if self.started_at else None,
            ended_at=self.ended_at.isoformat() if self.ended_at else None,
            limit_s=self.limit_s,
            page=self.page,
            checked=self.checked,
            in_use=self.in_use,
            worker_id=self.worker_id,
            result=self.result,
            reason=self.reason,
            stopped_in=self.stopped_in,
            error_code=self.error_code,
            error_detail=self.error_detail,
            seconds=round(seconds, 2) if seconds is not None else None,
        )

    def set_limits(self, limits: DriverLimitsSpec, turn: Optional[asyncio.Lock] = None) -> None:
        self.limit_s = limits.read_seconds
        self.concurrent = limits.concurrent_reads
        self.turn = turn

    def update(self, **fields: Any) -> None:
        """Change the run and announce it. Unknown names are refused: a typo is a bug, not a no-op."""
        if self.finished:
            return
        for key, val in fields.items():
            if key not in _UPDATABLE:
                raise AttributeError(f"a read run has no field {key!r}")
            setattr(self, key, ReadStage(val) if key == "stage" else val)
        self._emit()

    def _emit(self) -> None:
        if not self._register:
            return
        try:
            from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

            emit_tag(
                f"ingest.{self.provider}.sync.progress",
                target_of("data_source", self.source_id),
                self.value().model_dump(mode="json"),
            )
        except Exception:  # noqa: BLE001 — progress is a view; it never fails a read
            logger.debug("[ingest] progress tag failed for %s", self.source_id, exc_info=True)

    # ── the stop ──
    def ask_stop(self, reason: StopReason) -> bool:
        """Stop this read now; False when nothing is running to stop."""
        if self.finished or self.stage == ReadStage.SAVING:
            return False
        self._stop_asked = reason
        if self._wake is not None:
            self._wake.set()
        return True

    async def read(self, work: Callable[[], Awaitable[T]]) -> T:
        """Run ``work`` (the reading half of a cycle) under this run's slot, limit and stop. Raises
        ``ReadStopped`` when it is stopped; ``work``'s own exception otherwise."""
        self._wake = asyncio.Event()
        if self._stop_asked is not None:
            raise self._stopped(self._stop_asked)
        async with self._slot():
            self.started_at = _now()
            self.update(stage=ReadStage.CONNECTING)
            task = asyncio.ensure_future(work())
            waker = asyncio.ensure_future(self._wake.wait())
            try:
                done, _ = await asyncio.wait({task, waker}, timeout=self.limit_s, return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                task.cancel()
                raise
            finally:
                waker.cancel()
            if task in done:
                return task.result()
            reason = self._stop_asked or StopReason.TIMEOUT
            await _abandon(task, self)
            raise self._stopped(reason)

    def _stopped(self, reason: StopReason) -> ReadStopped:
        self.reason, self.stopped_in = reason, self.stage
        return ReadStopped(reason, self.stage, self.limit_s)

    @asynccontextmanager
    async def _slot(self) -> AsyncIterator[None]:
        """This read's turn (``Source.takes_turns_on``), then one of the driver's read slots."""
        pool = _pool(self.provider, "read", self.concurrent)
        held: list[Any] = []
        try:
            for gate in (self.turn, pool.gate if pool is not None else None):
                if gate is not None:
                    await self._take(gate, pool.in_use if pool is not None else 0)
                    held.append(gate)
            if pool is not None:
                pool.in_use += 1
            try:
                yield
            finally:
                if pool is not None:
                    pool.in_use -= 1
        finally:
            for gate in reversed(held):
                gate.release()

    async def _take(self, gate: Any, in_use: int) -> None:
        """Wait for ``gate`` in ``queued``; a stop ends the wait."""
        if not gate.locked():
            await gate.acquire()
            return
        self.update(stage=ReadStage.QUEUED, in_use=in_use)
        got = asyncio.ensure_future(gate.acquire())
        waker = asyncio.ensure_future(self._wake.wait())
        try:
            await asyncio.wait({got, waker}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            got.cancel()
            raise
        finally:
            waker.cancel()
        if not got.done() or got.cancelled():
            got.cancel()
            got.add_done_callback(lambda f: gate.release() if not f.cancelled() and f.exception() is None else None)
            raise self._stopped(self._stop_asked or StopReason.USER)

    # ── the end ──
    def fail(self, code: Optional[str], detail: Optional[str]) -> None:
        """The cycle recorded a failure (``sync._fail_source``). A stopped read stays stopped."""
        if self.reason is None:
            self.error_code, self.error_detail = code, detail

    def end(self, report: Optional["IngestReport"] = None) -> None:
        if self.finished:
            return
        self.ended_at = _now()
        if self.reason is not None:
            self.stage = ReadStage.STOPPED
        elif self.error_code:
            self.stopped_in = self.stage
            self.stage = ReadStage.FAILED
        else:
            self.stage = ReadStage.DONE
            if report is not None:
                self.result = ReadResultSpec(
                    created=report.created, updated=report.updated, unchanged=report.unchanged, removed=report.removed
                )
        self._emit()
        if self._register:
            logger.info("[ingest] read %s", self.log_line())

    def log_line(self) -> str:
        v = self.value()
        head = f"{self.provider}/{self.name} trigger={self.trigger} {v.seconds if v.seconds is not None else 0:.2f}s {self.stage.value}"
        if self.stage == ReadStage.STOPPED:
            return f"{head} reason={self.reason.value if self.reason else '?'} stage={self.stopped_in.value if self.stopped_in else '?'}"
        if self.stage == ReadStage.FAILED:
            return f"{head} code={self.error_code}"
        r = self.result or ReadResultSpec()
        return f"{head} created={r.created} updated={r.updated} unchanged={r.unchanged} removed={r.removed}"


_UPDATABLE = frozenset({"stage", "page", "checked", "in_use", "worker_id"})


async def _abandon(task: "asyncio.Future[Any]", handle: Any) -> None:
    """Cancel a read or send and stop waiting for it: a short grace to free what it holds (a driver's
    ``finally``, ``on_stop``), never longer. Whatever it returns afterwards goes nowhere."""
    handle.stopping = True
    task.cancel()
    await asyncio.wait({task}, timeout=STOP_GRACE_SECONDS)
    task.add_done_callback(_collect)


def _collect(task: "asyncio.Future[Any]") -> None:
    """An abandoned read's ending, read so asyncio does not warn; it changes nothing."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.debug("[ingest] an abandoned read ended with %r", exc)


# ── the module's surface ───────────────────────────────────────────────────────


def current_run() -> Optional[ReadRun]:
    run = read_context.get()
    return run if isinstance(run, ReadRun) else None


def enter(run: ReadRun):
    """Make ``run`` the current one for this coroutine (and every task it starts); returns the reset token.
    The contract's ``read_context`` is the one handle: ``report_progress`` and ``_blocking`` read it."""
    return read_context.set(run)


def leave(token) -> None:
    read_context.reset(token)


def last_run(source_id: str) -> Optional[ReadProgressSpec]:
    run = _RUNS.get(str(source_id))
    return run.value() if run is not None else None


def stop(source_id: str, reason: StopReason = StopReason.USER) -> bool:
    """Stop a source's running read; False when none is running."""
    run = _RUNS.get(str(source_id))
    return run.ask_stop(reason) if run is not None else False


async def limited_send(driver: Any, row: Any, work: Callable[[], Awaitable[T]]) -> T:
    """One send in its turn (``Source.takes_turns_on``), under the driver's send limit and slots. Past the limit the send is cancelled and its
    outcome is unknown -- it may or may not have reached the other side."""
    limits = limits_for(row, driver)
    pool = _pool(str(getattr(driver, "provider", "") or ""), "send", limits.concurrent_sends)
    async with (turn_for(row, driver) or _nothing()), (pool.gate if pool is not None else _nothing()):
        handle = _SendHandle()
        token = read_context.set(handle)  # the task copies it: ``_blocking`` frees a stopped send's socket
        try:
            task = asyncio.ensure_future(work())
        finally:
            read_context.reset(token)
        try:
            done, _ = await asyncio.wait({task}, timeout=limits.send_seconds)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if task in done:
            return task.result()
        await _abandon(task, handle)
        raise OutcomeUnknown(
            f"did not answer in {_clock(limits.send_seconds)} — the message may or may not have been sent; "
            "check the channel before sending it again"
        )


class _SendHandle:
    """A send's stop handle (``sources.base.read_context``): no progress, only ``stopping``."""

    stopping = False

    def update(self, **fields: Any) -> None:
        pass


@asynccontextmanager
async def _nothing() -> AsyncIterator[None]:
    yield


def _reset_for_tests() -> None:
    _RUNS.clear()


__all__ = [
    "DEFAULT_READ_SECONDS",
    "DEFAULT_SEND_SECONDS",
    "STOP_GRACE_SECONDS",
    "ReadRun",
    "ReadStopped",
    "current_run",
    "effective_limits",
    "enter",
    "last_run",
    "leave",
    "limited_send",
    "READ_STOPS_BEFORE_PARK",
    "limits_for",
    "stop",
]
