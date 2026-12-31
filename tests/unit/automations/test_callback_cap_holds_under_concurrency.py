"""A session's callback cap holds when callbacks are set at once (check, save and link are one step)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.trigger import MAX_PENDING_CALLBACKS, Trigger


@pytest.mark.long  # 1.3s: 20 real callbacks are saved and armed
async def test_callbacks_set_at_once_stay_under_the_sessions_cap():
    session = AgenticProcess(name="cap", pty_mode=False, visible=False)
    await session.save()
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1)

    asked = [session.call_back(f"wake {i}", at=tomorrow) for i in range(MAX_PENDING_CALLBACKS + 1)]
    await asyncio.gather(*asked, return_exceptions=True)

    waiting = [t for t in await Trigger.get_all({}) if t.calls_back(session)]
    try:
        assert len(waiting) <= MAX_PENDING_CALLBACKS
    finally:
        for rule in waiting:
            await rule.cancel()
