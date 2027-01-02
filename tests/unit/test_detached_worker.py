"""A detached worker — one still running a session with no terminal attached — is not dead.

2026-12-03: a worker lost its PTY link, the backend counted it dead, and a trigger's wake launched a
second ``claude --resume`` beside it; both answered the callback. Now the state has a name, a trigger
aimed at it is reported *Missed trigger* (Reason: Detached process) instead of relaunching, and Run now
ends the worker first.
"""

from __future__ import annotations

import os
import subprocess
import sys
from unittest.mock import AsyncMock, patch

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process.agentic_process import DETACHED_REASON, AgenticProcess
from flow_sdk.builtin.shell import Shell
from flow_sdk.instance_settings import get_instance_settings

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


@pytest.fixture(autouse=True)
def blobs(tmp_path):
    from flow_sdk.request_context import methods as ctx
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver

    ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    yield
    ctx.set_default_test_storage_fallback(None)


async def test_a_worker_on_the_session_with_no_terminal_is_detached_and_terminate_ends_it():
    sid = str(mint_uuid())
    env = {**os.environ, "FLOW_INSTANCE": get_instance_settings().instance_name}
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--resume", sid], env=env)
    try:
        shell = Shell(name="t", last_launch_cmd={"session_id": sid})
        assert [p.pid for p in await shell.detached_workers()] == [worker.pid]
        await shell.terminate_worker()
        assert worker.wait(timeout=5) is not None
        assert not await shell.is_detached()
    finally:
        worker.kill()
        worker.wait()


async def test_a_trigger_does_not_relaunch_beside_a_detached_worker():
    process, rule = AgenticProcess(name="p"), object()
    with patch.object(AgenticProcess, "is_detached", AsyncMock(return_value=True)), \
         patch.object(AgenticProcess, "start_pty", AsyncMock()) as start, \
         patch("flow_sdk.app.automation_message.report_missed", AsyncMock()) as missed:
        result = await process.deliver_when_idle("hi", source="trigger", trigger=rule)
    assert result.ran is False
    start.assert_not_awaited()
    missed.assert_awaited_once()
    assert missed.await_args.args == (rule, DETACHED_REASON)


@pytest.mark.long  # ~1s -- two real message sends
async def test_a_missed_trigger_is_said_once_per_streak_with_run_now():
    from flow_sdk.app.automation_message import report_missed
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.conversation_channel import AUTOMATIONS
    from flow_sdk.builtin.trigger import Trigger

    rule = await Trigger(name="Remind me").save()
    with patch("flow_sdk.notifications.notify_message_arrival", AsyncMock()):
        assert await report_missed(rule, DETACHED_REASON) is not None
        assert await report_missed(rule, DETACHED_REASON) is None, "the same miss again is not said twice"

    [conv] = await Conversation.get_all({"channel": AUTOMATIONS.name, "channel_source_id": str(rule.typeid)})
    [message] = await conv.messages()
    card = message.card()
    assert card["status"] == "missed" and card["summary"] == f"{DETACHED_REASON}, so this run did not happen."
    assert message.text == f"{DETACHED_REASON}."
    assert {"label": "Reason", "value": DETACHED_REASON} in card["details"]
    assert card["actions"] == [{"label": "Run now", "path": f"/api/v1/graph/trigger/{rule.id}/run-now"}]
