"""Unit tests for the standardized ``switch-mode`` action — the single backend
seam the frontend ``AgenticProcess.switchMode(mode)`` (ribbon chat⇄terminal
toggle) calls. Mirrors the vitest ``agentic-process-switch-mode.test.ts``.

Transport switch over ONE logical session; routing stays ``headless == !visible``:
  - ``cli``         → headless (kill PTY, visible=False, pty_mode=False)
  - ``interactive`` → PTY (the canonical ``start_pty`` path, visible=True)

Both directions arrive here, and only here: ``→terminal`` used to call the
unguarded ``open`` instead (FLOWPAD-2130).

Request-body is supplied via the same ``get_current_request_info`` mock the
existing fork-action tests use — the HTTP transport boundary, not the logic.
"""

import asyncio
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.fs_store.record_paths import (
    get_default_records_data_root,
    get_default_records_root,
    set_default_records_data_root,
    set_default_records_root,
)
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from tests.unit._graph_client import call_local
from tests.utils.harness_installed import funding_not_under_test  # noqa: F401 — a fixture

# Spawn mechanics, not funding: CI has no vendor CLI signed in (tests/utils/harness_installed.py).
pytestmark = pytest.mark.usefixtures("funding_not_under_test")


@pytest.fixture(autouse=True)
def use_tmp_records_root(tmp_path):
    orig_root = get_default_records_root()
    orig_data_root = get_default_records_data_root()
    set_default_records_root(tmp_path)
    set_default_records_data_root(tmp_path)
    yield tmp_path
    set_default_records_root(orig_root)
    set_default_records_data_root(orig_data_root)


def _proc(**kwargs) -> AgenticProcess:
    return AgenticProcess(id=str(uuid.uuid4()), **kwargs)


def _req(mode: str, **body) -> MagicMock:
    req = MagicMock()
    req.get_post_data = AsyncMock(return_value={"mode": mode, **body})
    # Explicit: a bare MagicMock would be assigned onto the entity field.
    req.request_connection_id = None
    return req


@pytest.mark.asyncio
async def test_switch_mode_cli_flips_to_headless():
    """mode=cli kills the PTY intent and persists visible=False + pty_mode=False."""
    proc = _proc(visible=True, pty_mode=True)  # no shell_id → nothing to kill

    with patch(
        "flow_sdk.builtin.agentic_process.agentic_process.get_current_request_info",
        return_value=_req("cli"),
    ):
        resp = await proc.switch_mode()

    assert isinstance(resp, ApiSuccessResponse)
    assert resp.data["visible"] is False
    assert resp.data["pty_mode"] is False


@pytest.mark.asyncio
async def test_switch_mode_cli_over_a_dead_pty_still_flips_to_headless():
    """The worker ended on its own and took the PTY along: asking whether it runs raises,
    and Chat must still be one click away — there is nothing left to exit."""
    proc = _proc(visible=True, pty_mode=True, shell_id=str(uuid.uuid4()))

    with (
        patch(
            "flow_sdk.builtin.agentic_process.agentic_process.get_current_request_info",
            return_value=_req("cli"),
        ),
        patch.object(AgenticProcess, "is_running", new=AsyncMock(side_effect=RuntimeError("PTY session is not alive"))),
        patch.object(AgenticProcess, "exit", new=AsyncMock()) as exit_,
    ):
        resp = await proc.switch_mode()

    assert isinstance(resp, ApiSuccessResponse)
    assert resp.data["pty_mode"] is False
    exit_.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_recovery_that_raced_the_switch_to_cli_does_not_bring_the_pty_back():
    """The watchdog saw a dead PTY while the switch was ending it. It waits for the
    switch (one lock), then reads a row that is on chat: nothing is started."""
    proc = _proc(visible=True, pty_mode=True, shell_id=str(uuid.uuid4()))
    await proc.save()
    racing: list[asyncio.Task] = []

    async def exit_while_the_watchdog_arrives(self):
        racing.append(asyncio.create_task(proc.start_pty(recovering=True)))
        await asyncio.sleep(0)  # the recovery is now waiting on the lock

    with (
        patch.object(AgenticProcess, "is_running", new=AsyncMock(return_value=True)),
        patch.object(AgenticProcess, "exit", new=exit_while_the_watchdog_arrives),
        patch.object(AgenticProcess, "_perform_open", new=AsyncMock()) as launch,
    ):
        switched = await proc._enter_cli_mode()
        recovered = await racing[0]

    assert isinstance(switched, ApiSuccessResponse) and switched.data["pty_mode"] is False
    assert isinstance(recovered, ApiFailResponse) and recovered.status_code == 409
    launch.assert_not_awaited()


@pytest.mark.asyncio
async def test_switch_mode_interactive_routes_to_open():
    """mode=interactive dispatches to the canonical PTY open path with visible=True.
    ``terminal_theme`` rides along because this is now the only route the UI takes
    to a PTY — the launch must match ``open``'s, palette included.
    """
    proc = _proc(visible=False, pty_mode=False)
    sentinel = ApiSuccessResponse(data={"opened": True})

    with (
        patch.object(AgenticProcess, "start_pty", new_callable=AsyncMock) as mock_open,
        patch(
            "flow_sdk.builtin.agentic_process.agentic_process.get_current_request_info",
            return_value=_req("interactive", theme="dark"),
        ),
    ):
        mock_open.return_value = sentinel
        resp = await proc.switch_mode()

    mock_open.assert_called_once_with(instruction=None, visible=True, retry=True, terminal_theme="dark")
    assert resp is sentinel


@pytest.mark.asyncio
async def test_switch_mode_rejects_a_body_the_union_does_not_allow():
    """The tagged union is the contract: a theme that is not a palette, a field
    the other arm owns, and a dropped field are all refusals now — not silent
    coercion (the old handler mapped an unknown theme to None)."""
    proc = _proc(visible=False, pty_mode=False)

    for body, needle in (
        ({"mode": "interactive", "theme": "solarized"}, "theme"),
        ({"mode": "cli", "theme": "dark"}, "theme"),
        ({"mode": "interactive", "cols": 200}, "cols"),
    ):
        with (
            patch.object(AgenticProcess, "start_pty", new_callable=AsyncMock) as mock_open,
            patch(
                "flow_sdk.builtin.agentic_process.agentic_process.get_current_request_info",
                return_value=_req(body.pop("mode"), **body),
            ),
        ):
            resp = await proc.switch_mode()

        assert isinstance(resp, ApiFailResponse), body
        assert needle in resp.message, (needle, resp.message)
        mock_open.assert_not_called()


@pytest.mark.asyncio
async def test_failed_open_restores_headless_transport_and_latches_failure():
    """A failed PTY launch leaves the prior chat transport coherent and retryable."""
    shell_id = str(uuid.uuid4())
    proc = _proc(
        visible=False,
        pty_mode=False,
        status="closed",
        shell_id=shell_id,
        session_id=str(uuid.uuid4()),
    )

    with (
        patch.object(AgenticProcess, "reap_if_orphaned", new_callable=AsyncMock, return_value=False),
        patch.object(AgenticProcess, "shell", new_callable=AsyncMock, return_value=None),
        patch.object(AgenticProcess, "get_project", new_callable=AsyncMock),
        patch.object(
            AgenticProcess,
            "prepare_system_instruction_assets",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch.object(
            AgenticProcess,
            "_finalized_restart_cli_options",
            side_effect=RuntimeError("C15 spawn failed"),
        ),
        patch.object(AgenticProcess, "save", new_callable=AsyncMock),
    ):
        result = await proc._perform_open(None, True, retry=True)

    assert isinstance(result, ApiFailResponse)
    assert result.message == "C15 spawn failed"
    assert proc.status == "error.unknown"
    assert proc.start_failure == "C15 spawn failed"
    assert proc.visible is False
    assert proc.pty_mode is False
    assert proc.shell_id == shell_id


@pytest.mark.asyncio
async def test_failed_launch_after_shell_bind_stops_partial_shell_and_rolls_back():
    """A launch that fails AFTER binding a fresh shell must stop that partial
    transport and roll ``shell_id``/``visible``/``pty_mode`` back to the prior
    (headless) state — the deeper failure point the pre-shell test above
    doesn't reach."""
    prior_shell_id = str(uuid.uuid4())
    proc = _proc(
        visible=False,
        pty_mode=False,
        status="closed",
        shell_id=prior_shell_id,
        session_id=str(uuid.uuid4()),
        shell_mode=True,  # legacy branch: first shell call is start_pty → raise
    )

    launch_shell = MagicMock()
    launch_shell.id = str(uuid.uuid4())
    launch_shell.start_pty = AsyncMock(
        side_effect=RuntimeError("PTY environment value for 'BAD' contains an embedded NUL")
    )
    launch_shell.stop = AsyncMock()

    with (
        patch.object(AgenticProcess, "reap_if_orphaned", new_callable=AsyncMock, return_value=False),
        patch.object(AgenticProcess, "shell", new_callable=AsyncMock, return_value=None),
        patch.object(AgenticProcess, "get_project", new_callable=AsyncMock),
        patch.object(
            AgenticProcess,
            "prepare_system_instruction_assets",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            AgenticProcess,
            "_get_or_create_shell",
            new_callable=AsyncMock,
            return_value=launch_shell,
        ),
        patch.object(AgenticProcess, "save", new_callable=AsyncMock),
    ):
        result = await proc._perform_open(None, True, retry=True)

    assert isinstance(result, ApiFailResponse)
    assert "embedded NUL" in result.message
    # The partially created transport is stopped, not left half-open.
    launch_shell.stop.assert_awaited_once()
    # Full rollback: the entity points at the PRIOR shell/transport again.
    assert proc.shell_id == prior_shell_id
    assert proc.visible is False
    assert proc.pty_mode is False
    assert proc.status == "error.unknown"
    # Fresh failure latches (no pre-existing latch was cleared by this retry),
    # so auto-recovery won't spin on a spawn that can't succeed.
    assert proc.start_failure == result.message


@pytest.mark.asyncio
async def test_switch_mode_unknown_rejected():
    """An unrecognized mode is a clean ApiFailResponse, not a silent no-op."""
    proc = _proc(visible=True, pty_mode=True)

    with patch(
        "flow_sdk.builtin.agentic_process.agentic_process.get_current_request_info",
        return_value=_req("bogus"),
    ):
        resp = await proc.switch_mode()

    assert isinstance(resp, ApiFailResponse)
    assert "unknown mode" in resp.message


def _background_transcript(path, *, finished: bool):
    """A PTY transcript where the agent launched a background shell; ``finished``
    appends the task-notification Claude Code writes when that shell ends."""
    import json

    lines = [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_bg1",
                        "name": "Bash",
                        "input": {"command": "sleep 30", "run_in_background": True},
                    }
                ]
            },
        },
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_bg1",
                        "content": "Command running in background with ID: b1",
                    }
                ]
            },
            "toolUseResult": {"backgroundTaskId": "b1"},
        },
    ]
    if finished:
        lines.append(
            {
                "type": "user",
                "message": {
                    "content": "<task-notification>\n<task-id>b1</task-id>\n<tool-use-id>toolu_bg1</tool-use-id>\n<status>completed</status>\n</task-notification>"
                },
            }
        )
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    return path


@pytest.mark.asyncio
@pytest.mark.parametrize("finished", [False, True])
async def test_switch_to_cli_waits_for_background_tasks(tmp_path, finished):
    """Leaving the PTY would kill a still-running background shell with it, so
    mode=cli 409s until its task-notification lands — then it switches."""
    from unittest.mock import PropertyMock

    from flow_sdk.builtin.agentic_process.agentic_process import BACKGROUND_TASKS_RUNNING

    transcript = _background_transcript(tmp_path / "session.jsonl", finished=finished)
    proc = _proc(visible=True, pty_mode=True)  # no shell_id → nothing to kill

    with (
        patch.object(AgenticProcess, "transcript_path", new_callable=PropertyMock, return_value=transcript),
        patch(
            "flow_sdk.builtin.agentic_process.agentic_process.get_current_request_info",
            return_value=_req("cli"),
        ),
    ):
        resp = await proc.switch_mode()

    if finished:
        assert isinstance(resp, ApiSuccessResponse)
        assert resp.data["pty_mode"] is False
    else:
        assert isinstance(resp, ApiFailResponse)
        assert resp.status_code == 409
        assert resp.message == BACKGROUND_TASKS_RUNNING


@pytest.mark.asyncio
async def test_a_background_task_the_agent_stopped_does_not_hold_the_switch():
    """The agent ends its own background task with ``TaskStop``, and Claude Code writes no
    task-notification for that: only the stop's own result says the task is gone. No patches:
    a saved process, its transcript in the Claude home, and the request the toggle sends."""
    import json

    from flow_sdk.builtin.agentic_process.agentic_process import BACKGROUND_TASKS_RUNNING
    from flow_sdk.instance_settings import get_instance_settings

    folder = get_instance_settings().claude_projects_dir / "-stopped-task"
    folder.mkdir(parents=True, exist_ok=True)
    transcript = _background_transcript(folder / f"{uuid.uuid4()}.jsonl", finished=False)
    proc = await _proc(visible=True, pty_mode=True, worker_type="claude_code", session_id=transcript.stem).save()
    switch = ("POST", f"agentic_process/{proc.id}/switch-mode", {"mode": "cli"})

    resp = await call_local(*switch)
    assert (resp.status_code, resp.json()["message"]) == (409, BACKGROUND_TASKS_RUNNING), resp.text

    stop = {"type": "tool_use", "id": "toolu_stop", "name": "TaskStop", "input": {"task_id": "b1"}}
    stopped = {"message": "Successfully stopped task: b1 (sleep 30)", "task_id": "b1", "task_type": "local_bash"}
    result = {"type": "tool_result", "tool_use_id": "toolu_stop", "content": json.dumps(stopped)}
    with transcript.open("a") as f:
        f.write(json.dumps({"type": "assistant", "message": {"content": [stop]}}) + "\n")
        f.write(json.dumps({"type": "user", "message": {"content": [result]}, "toolUseResult": stopped}) + "\n")

    resp = await call_local(*switch)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["pty_mode"] is False
