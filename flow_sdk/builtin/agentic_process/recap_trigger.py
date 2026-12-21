"""When a session starts to need its person, its recap is written; when it stops, the recap goes.

``note`` is called from the one place a session's status is decided. It only schedules: the
recap takes seconds, and neither the status write nor a request waits for it.
"""

from __future__ import annotations

import asyncio
import logging
import time

from flow_sdk import toplog
from flow_sdk.builtin.agentic_process.launch_health import BLOCKING_CODES
from flow_sdk.builtin.agentic_process.recap_run import TIMEOUT_STATUS, NoRecap, forget_agent, runs_root, write_recap
from flow_sdk.request_context.detached import create_detached_task

_log = logging.getLogger(__name__)

#: Recap agents running at once: a burst of sessions ending together queues, it does not fan out.
MAX_RUNS = 3

#: session id -> (the status the recap is for, its task). Keyed by id: one row has many instances.
_RUNS: dict[str, tuple[str, asyncio.Task]] = {}
#: Clears still being written (a test waits for them).
_CLEARS: set[asyncio.Task] = set()
_slots: asyncio.Semaphore | None = None
#: Off until the server turns it on (``start``): a script or a test that moves a status launches no agent.
_on = False
#: A timed-out turn the recap judged still working gets this many more looks; then it is stuck.
MAX_RECHECKS = 3


class _Extension:
    """A timed-out turn given more time: how many looks it had, until when, and the task that looks again."""

    def __init__(self, looks: int, until: float, recheck: asyncio.Task) -> None:
        self.looks, self.until, self.recheck = looks, until, recheck


#: session id -> the extra time its timed-out turn was given in this turn.
_EXTENDED: dict[str, _Extension] = {}


def _end_extension(process_id: str) -> None:
    held = _EXTENDED.pop(process_id, None)
    if held is not None and held.recheck is not asyncio.current_task():
        held.recheck.cancel()


def in_grace(process_id: str) -> bool:
    """The recap gave this turn more time: a tail that still reads "timed out" is not believed yet."""
    held = _EXTENDED.get(process_id)
    return held is not None and time.monotonic() < held.until


def _is_launch_screen_block(status: str, launch_failure: dict | None) -> bool:
    """True for deterministic pre-turn launch-screen prompts (folder trust, first-run
    setup, bypass confirmation). These already carry a structured launch_failure card
    with a one-click fix and have no conversation transcript to summarize with an LLM."""
    if isinstance(launch_failure, dict) and launch_failure.get("code") in BLOCKING_CODES:
        return True
    prefix, _, code = status.partition(".")
    return prefix == "error" and code in BLOCKING_CODES


def note(process_id: str, status: str, needs_you: bool, *, needed_you: bool, launch_failure: dict | None = None) -> None:
    """A session's status was decided: *needs_you* now, *needed_you* before. *launch_failure* is why it
    cannot run, when that is the reason: the row that says so is saved only after this call."""
    if not _on:
        return
    if status not in (TIMEOUT_STATUS, "working"):
        _end_extension(process_id)
    held = _RUNS.get(process_id)
    if needs_you:
        if _is_launch_screen_block(status, launch_failure):
            if held is not None:
                held[1].cancel()
                _RUNS.pop(process_id, None)
            toplog.log("needs_you", "recap skipped process=%s status=%s reason=launch_screen_block", process_id, status)
            return
        if held is not None and held[0] == status:
            toplog.log("needs_you", "recap already running process=%s status=%s", process_id, status)
            return
        if held is not None:
            held[1].cancel()
        toplog.log("needs_you", "recap scheduled process=%s status=%s running=%d", process_id, status, len(_RUNS))
        _RUNS[process_id] = (status, create_detached_task(_run(process_id, status, launch_failure), name=f"recap-{process_id[:8]}"))
        return
    if held is not None:
        held[1].cancel()
        _RUNS.pop(process_id, None)
    if held is not None or needed_you:
        toplog.log("needs_you", "recap clear process=%s status=%s cancelled_run=%s", process_id, status, held is not None)
        task = create_detached_task(_store(process_id, None), name=f"recap-clear-{process_id[:8]}")
        _CLEARS.add(task)
        task.add_done_callback(_CLEARS.discard)


async def _store(process_id: str, recap: dict | None, *, for_status: str | None = None) -> bool:
    """Write the session's ``recap`` field. A recap lands only while the session still needs its person in *for_status*."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle

    stored = await AgenticProcess.get_by_id(process_id)
    if stored is None or stored.recap == recap:
        toplog.log("needs_you", "recap store skip process=%s reason=%s", process_id, "gone" if stored is None else "unchanged")
        return False
    if recap is not None and not (stored.needs_you and stored.status == for_status):
        toplog.log("needs_you", "recap store dropped (stale) process=%s for=%s now=%s needs_you=%s",
                   process_id, for_status, stored.status, stored.needs_you)
        return False
    if recap is None:
        toplog.log("needs_you", "recap cleared process=%s", process_id)
    await stored._db.update_existing_data_fields(stored.id, stored.type, {"recap": recap})
    stored.recap = recap
    await stored.notify_updated()
    return True


async def _run(process_id: str, status: str, launch_failure: dict | None) -> None:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle

    global _slots
    if _slots is None:
        _slots = asyncio.Semaphore(MAX_RUNS)
    t0 = time.monotonic()
    try:
        async with _slots:
            toplog.log("needs_you", "recap run start process=%s status=%s slot_wait_ms=%.0f",
                       process_id, status, (time.monotonic() - t0) * 1000)
            process = await AgenticProcess.get_by_id(process_id)
            if process is None or process.hub_route:
                toplog.log("needs_you", "recap run skip process=%s reason=%s", process_id, "gone" if process is None else "hub_route")
                return
            recap = await write_recap(process, status=status, launch_failure=launch_failure)
        toplog.log("needs_you", "recap written process=%s ms=%.0f suggestions=%d verdict=%s",
                   process_id, (time.monotonic() - t0) * 1000, len(recap.suggestions or []), recap.verdict)
        if status == TIMEOUT_STATUS:
            recap = await _judge_timeout(process, recap)
            if recap is None:
                return
        await _store(process_id, recap.model_dump(mode="json"), for_status=status)
    except asyncio.CancelledError:
        toplog.log("needs_you", "recap run cancelled process=%s status=%s", process_id, status)
        raise
    except NoRecap as why:
        toplog.log("needs_you", "recap none process=%s why=%s", process_id, why)
        _log.info("no recap for session %s: %s", process_id, why)
    except Exception as err:
        toplog.log("needs_you", "recap failed process=%s err=%r", process_id, err)
        _log.exception("the recap of session %s failed", process_id)
    finally:
        if _RUNS.get(process_id, (None, None))[1] is asyncio.current_task():
            _RUNS.pop(process_id, None)


async def _judge_timeout(process, recap):
    """Act on the recap's verdict on a turn that read as timed out. Returns the recap to store while
    the session still needs its person (stuck), None when it was moved off the list."""
    from flow_sdk.builtin.agentic_process.session_status import StatusEvent  # noqa: PLC0415

    process_id = str(process.id)
    held = _EXTENDED.get(process_id)
    looks = (held.looks if held else 0) + 1
    verdict = recap.verdict or "stuck"
    if verdict == "working" and looks > MAX_RECHECKS:
        verdict = "stuck"
    toplog.log("needs_you", "timeout judged %s process=%s look=%d", verdict, process_id, looks)
    if verdict == "stuck":
        return recap.model_copy(update={"verdict": "stuck", "extra_minutes": None})
    if _RUNS.get(process_id, (None, None))[1] is asyncio.current_task():
        _RUNS.pop(process_id)  # the status this moves would otherwise cancel the task moving it
    if verdict == "working":
        seconds = (recap.extra_minutes or 5) * 60
        _end_extension(process_id)
        task = create_detached_task(_recheck(process_id, seconds), name=f"timeout-recheck-{process_id[:8]}")
        _EXTENDED[process_id] = _Extension(looks, time.monotonic() + seconds, task)
        await process.transition(StatusEvent.TURN_STARTED)
    else:  # done: the turn ended and the tail misread it; through working, the one way to a turn's end
        await process.transition(StatusEvent.TURN_STARTED, notify=False)
        await process.transition(StatusEvent.TURN_ENDED, goal_met=process._goal_met())
    return None


async def _recheck(process_id: str, after: float) -> None:
    """The extra time is up: read the worker again. Still quiet → timed out again → a new recap judges it."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle

    await asyncio.sleep(after)
    process = await AgenticProcess.get_by_id(process_id)
    if process is not None and process.status == "working":
        toplog.log("needs_you", "timeout recheck process=%s", process_id)
        await process.follow_worker()


async def start() -> None:
    """Turn the trigger on, and give every session that already needs its person and has no recap one."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter  # noqa: PLC0415

    global _on
    # A backend that died mid-recap left its agents behind; nothing of them may stay.
    for left in await AgenticProcess.local_rows(entities_filter=QueryFilter(match=ExpressionNode(workdir=str(runs_root())))):
        await forget_agent(str(left.typeid))
    _on = True
    rows = await AgenticProcess.local_rows(entities_filter=QueryFilter(match=ExpressionNode(needs_you=True)))
    if toplog.is_on("needs_you"):
        toplog.log("needs_you", "recap trigger on: needs_you=%d without_recap=%d", len(rows), sum(1 for r in rows if not r.recap))
    for row in rows:
        if not row.recap:
            note(str(row.id), row.status, True, needed_you=True, launch_failure=row.launch_failure)


async def stop() -> None:
    """Turn the trigger off and cancel what runs."""
    global _on, _slots
    _on, _slots = False, None  # the limiter belongs to the loop that ran it
    tasks = [task for _status, task in _RUNS.values()]
    _RUNS.clear()
    for pid in list(_EXTENDED):
        _end_extension(pid)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
