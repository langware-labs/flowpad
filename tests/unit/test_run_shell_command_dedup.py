"""Unit tests for ``AgenticProcess.run_shell_command`` double-click deduplication."""
from __future__ import annotations

import asyncio

import pytest

from flow_sdk.builtin.agentic_process import agentic_process as ap_mod
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.prompt_queue import PromptQueue
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse


def _make_process(monkeypatch: pytest.MonkeyPatch, pid: str = "proc-dedup-test") -> AgenticProcess:
    proc = AgenticProcess(id=pid)
    monkeypatch.setattr(proc, "_shell_escape", lambda: "!")

    async def _live() -> bool:
        return True

    monkeypatch.setattr(proc, "_is_live_pty", _live)
    ap_mod._last_shell_command.pop(pid, None)
    return proc


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.shell_command_dedup.rules: FAILING? read this tag's rules before
#       changing the repeat window, the lock or the queue check
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_double_click_within_window_and_rerun_after_window(monkeypatch: pytest.MonkeyPatch):
    now = 100.0
    monkeypatch.setattr(ap_mod.time, "monotonic", lambda: now)

    proc = _make_process(monkeypatch, "proc-dedup-1")
    typed: list[str] = []

    async def _fake_type(escape: str, command: str) -> ApiSuccessResponse:
        nonlocal now
        typed.append(command)
        now += 0.4  # typing took 400ms
        return ApiSuccessResponse(data={"status": "ran"})

    monkeypatch.setattr(proc, "_type_shell_command", _fake_type)

    r1 = await proc.run_shell_command("sh mark.sh line")
    assert r1.data == {"status": "ran"}

    # Immediate repeat (at t=100.4, within 1.0s of arrival at 100.0) is a double click.
    r2 = await proc.run_shell_command("sh mark.sh line")
    assert r2.data == {"status": "duplicate"}

    # A different command still runs immediately.
    r3 = await proc.run_shell_command("sh mark.sh quoted")
    assert r3.data == {"status": "ran"}

    # After the short window elapses, re-running the same command succeeds (not blocked for 5s).
    now += ap_mod._SHELL_COMMAND_REPEAT_S + 0.1
    r4 = await proc.run_shell_command("sh mark.sh quoted")
    assert r4.data == {"status": "ran"}
    assert typed == ["sh mark.sh line", "sh mark.sh quoted", "sh mark.sh quoted"]


@pytest.mark.asyncio
async def test_overlapping_click_during_slow_typing_is_deduplicated(monkeypatch: pytest.MonkeyPatch):
    now = 200.0
    monkeypatch.setattr(ap_mod.time, "monotonic", lambda: now)

    proc = _make_process(monkeypatch, "proc-dedup-2")
    started = asyncio.Event()
    release = asyncio.Event()
    typed: list[str] = []

    async def _slow_type(escape: str, command: str) -> ApiSuccessResponse:
        nonlocal now
        typed.append(command)
        started.set()
        await release.wait()
        now += 3.0  # typing lasted longer than _SHELL_COMMAND_REPEAT_S
        return ApiSuccessResponse(data={"status": "ran"})

    monkeypatch.setattr(proc, "_type_shell_command", _slow_type)

    class _NotifyingLock(asyncio.Lock):
        def __init__(self) -> None:
            super().__init__()
            self.second_waiting = asyncio.Event()

        async def acquire(self) -> bool:
            if self.locked():
                self.second_waiting.set()
            return await super().acquire()

    lock = _NotifyingLock()
    monkeypatch.setattr(ap_mod, "keyed_loop_lock", lambda _reg, _key: lock)

    first = asyncio.create_task(proc.run_shell_command("sh mark.sh line"))
    await started.wait()

    # Second click arrives 0.2s after the first while the first is still typing.
    now += 0.2
    second = asyncio.create_task(proc.run_shell_command("sh mark.sh line"))
    await lock.second_waiting.wait()

    release.set()
    r1, r2 = await asyncio.gather(first, second)
    assert r1.data == {"status": "ran"}
    assert r2.data == {"status": "duplicate"}
    assert typed == ["sh mark.sh line"]


@pytest.mark.asyncio
async def test_a_command_still_waiting_in_the_queue_is_not_queued_again(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """While the agent is busy a command waits in the queue, past the double-click window: clicked again
    there, it ran twice once the turn ended."""
    now = 400.0
    monkeypatch.setattr(ap_mod.time, "monotonic", lambda: now)
    monkeypatch.setattr(ap_mod, "is_turn_busy", lambda _process: True)

    async def _no_broadcast(_self) -> None:
        return None

    queue = PromptQueue(FSRef(tmp_path / "prompt_queue.json"))
    monkeypatch.setattr(AgenticProcess, "queue", property(lambda _self: queue))
    monkeypatch.setattr(AgenticProcess, "notify_updated", _no_broadcast)
    monkeypatch.setattr(AgenticProcess, "_schedule_queue_drain", lambda _self, _source: None)
    proc = _make_process(monkeypatch, "proc-dedup-4")

    first = await proc.run_shell_command("sh mark.sh line")
    assert first.data["status"] == "queued"

    now += 3.0
    again = await proc.run_shell_command("sh mark.sh line")
    assert again.data == {"status": "duplicate"}

    other = await proc.run_shell_command("sh mark.sh quoted")
    assert other.data["status"] == "queued"
    assert queue.prompts == ["! sh mark.sh line", "! sh mark.sh quoted"]

    # Delivered, it no longer waits: the next click is a real re-run.
    queue.pop()
    now += 3.0
    rerun = await proc.run_shell_command("sh mark.sh line")
    assert rerun.data["status"] == "queued"
    assert queue.prompts == ["! sh mark.sh quoted", "! sh mark.sh line"]


@pytest.mark.asyncio
async def test_failed_typing_does_not_block_retry(monkeypatch: pytest.MonkeyPatch):
    now = 300.0
    monkeypatch.setattr(ap_mod.time, "monotonic", lambda: now)

    proc = _make_process(monkeypatch, "proc-dedup-3")
    calls = 0

    async def _flaky_type(escape: str, command: str):
        nonlocal calls
        calls += 1
        if calls == 1:
            return ApiFailResponse(message="pty busy")
        return ApiSuccessResponse(data={"status": "ran"})

    monkeypatch.setattr(proc, "_type_shell_command", _flaky_type)

    r1 = await proc.run_shell_command("sh mark.sh line")
    assert isinstance(r1, ApiFailResponse)
    r2 = await proc.run_shell_command("sh mark.sh line")
    assert r2.data == {"status": "ran"}
    assert calls == 2
