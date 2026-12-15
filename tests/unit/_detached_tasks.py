"""Wait for the detached tasks a test started, on the test's own event loop.

``detached._DETACHED`` holds every detached task in the process, and tests share that process
with other loops: the ``hub_proxy`` suite's threaded desktop server keeps a file watch running on
its own loop, and a task an earlier test left behind stays on that test's closed loop.
``asyncio.gather`` refuses futures from two loops ("The future belongs to a different loop"), so
only the running loop's tasks are awaited.
"""

from __future__ import annotations

import asyncio

from flow_sdk.request_context import detached

#: Rounds before we call it a runaway: bounds task-starts-task recursion and FAILS when hit;
#: not a time budget.
_MAX_DRAIN_ROUNDS = 50


async def drain_detached() -> None:
    """Await every detached task on the running loop, including the ones those tasks start."""
    loop = asyncio.get_running_loop()
    current = asyncio.current_task()
    seen: set[asyncio.Task[object]] = set()
    for _ in range(_MAX_DRAIN_ROUNDS):
        tasks = [
            task for task in list(detached._DETACHED)
            if task is not current and task not in seen and task.get_loop() is loop
        ]
        if not tasks:
            break
        seen.update(tasks)
        await asyncio.gather(*tasks)
    else:
        raise RuntimeError("detached tasks never went quiet: a task keeps starting more work")
