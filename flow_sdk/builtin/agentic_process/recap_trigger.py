"""When a session starts to need its person, its recap is written; when it stops, the recap goes.

``note`` is called from the one place a session's status is decided. It only schedules: the
recap takes seconds, and neither the status write nor a request waits for it.
"""

from __future__ import annotations

import asyncio
import logging

from flow_sdk.builtin.agentic_process.recap_run import NoRecap, forget_agent, runs_root, write_recap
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


def note(process_id: str, status: str, needs_you: bool, *, needed_you: bool, launch_failure: dict | None = None) -> None:
    """A session's status was decided: *needs_you* now, *needed_you* before. *launch_failure* is why it
    cannot run, when that is the reason: the row that says so is saved only after this call."""
    if not _on:
        return
    held = _RUNS.get(process_id)
    if needs_you:
        if held is not None and held[0] == status:
            return
        if held is not None:
            held[1].cancel()
        _RUNS[process_id] = (status, create_detached_task(_run(process_id, status, launch_failure), name=f"recap-{process_id[:8]}"))
        return
    if held is not None:
        held[1].cancel()
        _RUNS.pop(process_id, None)
    if held is not None or needed_you:
        task = create_detached_task(_store(process_id, None), name=f"recap-clear-{process_id[:8]}")
        _CLEARS.add(task)
        task.add_done_callback(_CLEARS.discard)


async def _store(process_id: str, recap: dict | None, *, for_status: str | None = None) -> bool:
    """Write the session's ``recap`` field. A recap lands only while the session still needs its person in *for_status*."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle

    stored = await AgenticProcess.get_by_id(process_id)
    if stored is None or stored.recap == recap:
        return False
    if recap is not None and not (stored.needs_you and stored.status == for_status):
        return False
    await stored._db.update_existing_data_fields(stored.id, stored.type, {"recap": recap})
    stored.recap = recap
    await stored.notify_updated()
    return True


async def _run(process_id: str, status: str, launch_failure: dict | None) -> None:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle

    global _slots
    if _slots is None:
        _slots = asyncio.Semaphore(MAX_RUNS)
    try:
        async with _slots:
            process = await AgenticProcess.get_by_id(process_id)
            if process is None or process.hub_route:
                return
            recap = await write_recap(process, status=status, launch_failure=launch_failure)
        await _store(process_id, recap.model_dump(mode="json"), for_status=status)
    except NoRecap as why:
        _log.info("no recap for session %s: %s", process_id, why)
    except Exception:
        _log.exception("the recap of session %s failed", process_id)
    finally:
        if _RUNS.get(process_id, (None, None))[1] is asyncio.current_task():
            _RUNS.pop(process_id, None)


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
    for row in rows:
        if not row.recap:
            note(str(row.id), row.status, True, needed_you=True)


async def stop() -> None:
    """Turn the trigger off and cancel what runs."""
    global _on, _slots
    _on, _slots = False, None  # the limiter belongs to the loop that ran it
    tasks = [task for _status, task in _RUNS.values()]
    _RUNS.clear()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
